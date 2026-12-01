/* OpenBSD video(4) capture for wcnab.
 *
 * The ioctl sequence follows video(1): QUERYCAP, ENUM_FMT, ENUM_FRAMESIZES,
 * ENUM_FRAMEINTERVALS, QUERYCTRL, S_CTRL, S_FMT, S_PARM. Frames are read
 * with read(2). video(4) returns one frame per read and uvideo(4) advertises
 * V4L2_CAP_READWRITE. This program does not exec video(1). video(1) only
 * understands YUY2, UYVY, and YV12; the highest mode on a UVC camera is
 * often MJPEG, which is decoded here.
 *
 * Linux does not build or run this file.
 */
#ifndef __OpenBSD__
#error wcnab-obsd is the OpenBSD video(4) capture helper
#endif

#include <sys/types.h>
#include <sys/ioctl.h>
#include <sys/sysctl.h>
#include <sys/videoio.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <jpeglib.h>
#include <setjmp.h>

static volatile sig_atomic_t stop_flag;

static void
on_stop(int sig)
{
	(void)sig;
	stop_flag = 1;
}

static int
record_enabled(void)
{
	int mib[3];
	int rec;
	size_t sz;

	mib[0] = CTL_KERN;
	mib[1] = KERN_VIDEO;
	mib[2] = KERN_VIDEO_RECORD;
	rec = 0;
	sz = sizeof(rec);
	if (sysctl(mib, 3, &rec, &sz, NULL, 0) == -1)
		err(1, "kern.video.record");
	return rec;
}

static void
fourcc_str(uint32_t fmt, char out[5])
{
	out[0] = fmt & 0xff;
	out[1] = (fmt >> 8) & 0xff;
	out[2] = (fmt >> 16) & 0xff;
	out[3] = (fmt >> 24) & 0xff;
	out[4] = '\0';
}

static int
fourcc_id(const char *s, uint32_t *fmt)
{
	if (strcmp(s, "YUYV") == 0)
		*fmt = V4L2_PIX_FMT_YUYV;
	else if (strcmp(s, "UYVY") == 0)
		*fmt = V4L2_PIX_FMT_UYVY;
	else if (strcmp(s, "MJPG") == 0)
		*fmt = V4L2_PIX_FMT_MJPEG;
	else
		return -1;
	return 0;
}

static void
norm_name(const char *in, char *out, size_t outsz)
{
	size_t j = 0;
	int gap = 0;

	for (; *in != '\0' && j + 1 < outsz; in++) {
		unsigned char c = (unsigned char)*in;

		if (c >= 'A' && c <= 'Z')
			c = (unsigned char)(c - 'A' + 'a');
		if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) {
			out[j++] = (char)c;
			gap = 0;
		} else if (!gap && j > 0) {
			out[j++] = '_';
			gap = 1;
		}
	}
	if (j > 0 && out[j - 1] == '_')
		j--;
	out[j] = '\0';
	if (j == 0)
		strlcpy(out, "control", outsz);
}

static const char *
ctrl_type_name(uint32_t type)
{
	switch (type) {
	case V4L2_CTRL_TYPE_INTEGER:
		return "integer";
	case V4L2_CTRL_TYPE_BOOLEAN:
		return "boolean";
	case V4L2_CTRL_TYPE_MENU:
		return "menu";
	case V4L2_CTRL_TYPE_INTEGER_MENU:
		return "integer_menu";
	default:
		return "other";
	}
}

static int
ctrl_writable(const struct v4l2_queryctrl *q)
{
	uint32_t skip;

	if (q->flags & (V4L2_CTRL_FLAG_DISABLED | V4L2_CTRL_FLAG_GRABBED |
	    V4L2_CTRL_FLAG_READ_ONLY | V4L2_CTRL_FLAG_WRITE_ONLY |
	    V4L2_CTRL_FLAG_INACTIVE))
		return 0;
	skip = q->type != V4L2_CTRL_TYPE_INTEGER &&
	    q->type != V4L2_CTRL_TYPE_BOOLEAN &&
	    q->type != V4L2_CTRL_TYPE_MENU &&
	    q->type != V4L2_CTRL_TYPE_INTEGER_MENU;
	return !skip;
}

/* Same ids video(1) walks, plus the other processing-unit ids uvideo(4)
 * publishes. Unknown ids return EINVAL and are skipped. */
static const uint32_t ctrl_ids[] = {
	V4L2_CID_BRIGHTNESS,
	V4L2_CID_CONTRAST,
	V4L2_CID_SATURATION,
	V4L2_CID_HUE,
	V4L2_CID_GAMMA,
	V4L2_CID_GAIN,
	V4L2_CID_SHARPNESS,
	V4L2_CID_BACKLIGHT_COMPENSATION,
	V4L2_CID_WHITE_BALANCE_TEMPERATURE,
	V4L2_CID_AUTO_WHITE_BALANCE,
	V4L2_CID_POWER_LINE_FREQUENCY,
	V4L2_CID_HUE_AUTO,
	V4L2_CID_EXPOSURE,
	V4L2_CID_AUTOGAIN,
	V4L2_CID_HFLIP,
	V4L2_CID_VFLIP
};

static int
open_dev(const char *path)
{
	int fd;

	/* O_RDWR needs wpath. video(1) pledges the same set for a device query. */
	if (pledge("stdio rpath wpath video", NULL) == -1)
		err(1, "pledge");
	fd = open(path, O_RDWR);
	if (fd < 0)
		err(1, "%s", path);
	return fd;
}

static void
require_capture(int fd, const char *path)
{
	struct v4l2_capability cap;

	memset(&cap, 0, sizeof(cap));
	if (ioctl(fd, VIDIOC_QUERYCAP, &cap) < 0)
		err(1, "VIDIOC_QUERYCAP");
	if ((cap.device_caps & V4L2_CAP_VIDEO_CAPTURE) == 0)
		errx(1, "%s is not a capture device", path);
	if ((cap.device_caps & V4L2_CAP_READWRITE) == 0)
		errx(1, "%s does not support read(2)", path);
}

static int
query_one(int fd, uint32_t id, struct v4l2_queryctrl *q, struct v4l2_control *c)
{
	memset(q, 0, sizeof(*q));
	q->id = id;
	if (ioctl(fd, VIDIOC_QUERYCTRL, q) == -1) {
		if (errno == EINVAL)
			return 0;
		err(1, "VIDIOC_QUERYCTRL");
	}
	memset(c, 0, sizeof(*c));
	c->id = id;
	if (ioctl(fd, VIDIOC_G_CTRL, c) == -1) {
		if (errno == EINVAL)
			return 0;
		err(1, "VIDIOC_G_CTRL");
	}
	return 1;
}

static void
cmd_query(const char *path)
{
	struct v4l2_capability cap;
	struct v4l2_fmtdesc fmtdesc;
	struct v4l2_streamparm parm;
	int fd;
	size_t i;

	printf("record\t%d\n", record_enabled());
	fd = open_dev(path);
	require_capture(fd, path);
	memset(&cap, 0, sizeof(cap));
	if (ioctl(fd, VIDIOC_QUERYCAP, &cap) < 0)
		err(1, "VIDIOC_QUERYCAP");
	printf("driver\t%s\n", cap.driver);
	printf("card\t%s\n", cap.card);
	if (cap.device_caps & V4L2_CAP_READWRITE)
		printf("cap\treadwrite\n");
	if (cap.device_caps & V4L2_CAP_STREAMING)
		printf("cap\tstreaming\n");

	memset(&fmtdesc, 0, sizeof(fmtdesc));
	fmtdesc.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	while (ioctl(fd, VIDIOC_ENUM_FMT, &fmtdesc) == 0) {
		struct v4l2_frmsizeenum fsize;
		char fc[5];

		fourcc_str(fmtdesc.pixelformat, fc);
		printf("fmt\t%s\t%s\n", fc, fmtdesc.description);
		memset(&fsize, 0, sizeof(fsize));
		fsize.pixel_format = fmtdesc.pixelformat;
		while (ioctl(fd, VIDIOC_ENUM_FRAMESIZES, &fsize) == 0) {
			struct v4l2_frmivalenum ival;

			if (fsize.type != V4L2_FRMSIZE_TYPE_DISCRETE) {
				fsize.index++;
				continue;
			}
			printf("size\t%s\t%u\t%u\n", fc,
			    fsize.discrete.width, fsize.discrete.height);
			memset(&ival, 0, sizeof(ival));
			ival.pixel_format = fmtdesc.pixelformat;
			ival.width = fsize.discrete.width;
			ival.height = fsize.discrete.height;
			while (ioctl(fd, VIDIOC_ENUM_FRAMEINTERVALS, &ival) == 0) {
				if (ival.type == V4L2_FRMIVAL_TYPE_DISCRETE) {
					printf("ival\t%s\t%u\t%u\t%u\t%u\n", fc,
					    fsize.discrete.width,
					    fsize.discrete.height,
					    ival.discrete.numerator,
					    ival.discrete.denominator);
				}
				ival.index++;
				if (ival.type != V4L2_FRMIVAL_TYPE_DISCRETE)
					break;
			}
			fsize.index++;
		}
		fmtdesc.index++;
	}

	memset(&parm, 0, sizeof(parm));
	parm.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	if (ioctl(fd, VIDIOC_G_PARM, &parm) == 0) {
		printf("parm\t%u\t%u\n",
		    parm.parm.capture.timeperframe.numerator,
		    parm.parm.capture.timeperframe.denominator);
	}

	for (i = 0; i < sizeof(ctrl_ids) / sizeof(ctrl_ids[0]); i++) {
		struct v4l2_queryctrl q;
		struct v4l2_control c;
		char name[32];

		if (!query_one(fd, ctrl_ids[i], &q, &c))
			continue;
		norm_name((const char *)q.name, name, sizeof(name));
		printf("ctrl\t0x%08x\t%s\t%s\t%d\t%d\t%d\t%d\t%d\t0x%x\n",
		    q.id, name, ctrl_type_name(q.type),
		    q.minimum, q.maximum, q.step, q.default_value,
		    c.value, q.flags);
	}
	close(fd);
}

static void
set_ctrl(int fd, const struct v4l2_queryctrl *q, int32_t value)
{
	struct v4l2_control c;
	char name[32];

	norm_name((const char *)q->name, name, sizeof(name));
	c.id = q->id;
	c.value = value;
	if (ioctl(fd, VIDIOC_S_CTRL, &c) == -1)
		err(1, "VIDIOC_S_CTRL %s", name);
	if (ioctl(fd, VIDIOC_G_CTRL, &c) == -1)
		err(1, "VIDIOC_G_CTRL %s", name);
	printf("%s=%d\n", name, c.value);
}

static void
cmd_reset(const char *path, int no_awb)
{
	struct v4l2_queryctrl tempq;
	int fd, saw_awb = 0, have_temp = 0, awb_off = 0;
	size_t i;

	(void)record_enabled();
	memset(&tempq, 0, sizeof(tempq));
	fd = open_dev(path);
	require_capture(fd, path);
	for (i = 0; i < sizeof(ctrl_ids) / sizeof(ctrl_ids[0]); i++) {
		struct v4l2_queryctrl q;
		struct v4l2_control c;
		int32_t value;

		if (!query_one(fd, ctrl_ids[i], &q, &c))
			continue;
		if (!ctrl_writable(&q))
			continue;
		/* uvideo(4) rejects temperature while automatic white
		 * balance is on. video(1) turns auto off before setting it. */
		if (q.id == V4L2_CID_WHITE_BALANCE_TEMPERATURE) {
			tempq = q;
			have_temp = 1;
			continue;
		}
		value = q.default_value;
		if (q.id == V4L2_CID_AUTO_WHITE_BALANCE) {
			saw_awb = 1;
			if (no_awb)
				value = 0;
			if (value == 0)
				awb_off = 1;
		}
		set_ctrl(fd, &q, value);
	}
	if (have_temp && (awb_off || !saw_awb))
		set_ctrl(fd, &tempq, tempq.default_value);
	if (no_awb && !saw_awb)
		warnx("camera has no automatic white balance control");
	close(fd);
}

static int
clamp8(int v)
{
	if (v < 0)
		return 0;
	if (v > 255)
		return 255;
	return v;
}

/* Packed YUYV or UYVY (swap != 0) to RGB24. */
static void
yuyv_to_rgb(const uint8_t *src, uint8_t *dst, int width, int height, int swap)
{
	int row, col;

	for (row = 0; row < height; row++) {
		const uint8_t *s = src + (size_t)row * (size_t)width * 2;
		uint8_t *d = dst + (size_t)row * (size_t)width * 3;

		for (col = 0; col < width; col += 2) {
			int y0, y1, u, v, d_u, e;

			if (swap) {
				u = s[0];
				y0 = s[1];
				v = s[2];
				y1 = s[3];
			} else {
				y0 = s[0];
				u = s[1];
				y1 = s[2];
				v = s[3];
			}
			s += 4;
			d_u = u - 128;
			e = v - 128;
			d[0] = (uint8_t)clamp8(y0 + ((359 * e) >> 8));
			d[1] = (uint8_t)clamp8(y0 - ((88 * d_u + 183 * e) >> 8));
			d[2] = (uint8_t)clamp8(y0 + ((454 * d_u) >> 8));
			d[3] = (uint8_t)clamp8(y1 + ((359 * e) >> 8));
			d[4] = (uint8_t)clamp8(y1 - ((88 * d_u + 183 * e) >> 8));
			d[5] = (uint8_t)clamp8(y1 + ((454 * d_u) >> 8));
			d += 6;
		}
	}
}

struct jpg_err {
	struct jpeg_error_mgr pub;
	jmp_buf jmp;
};

static void
jpg_fail(j_common_ptr cinfo)
{
	struct jpg_err *errp = (struct jpg_err *)cinfo->err;

	longjmp(errp->jmp, 1);
}

static int
mjpeg_to_rgb(const uint8_t *src, unsigned long len, uint8_t *dst,
    int width, int height)
{
	struct jpeg_decompress_struct cinfo;
	struct jpg_err jerr;
	volatile int ready = 0;
	int y;

	memset(&cinfo, 0, sizeof(cinfo));
	cinfo.err = jpeg_std_error(&jerr.pub);
	jerr.pub.error_exit = jpg_fail;
	if (setjmp(jerr.jmp)) {
		if (ready)
			jpeg_destroy_decompress(&cinfo);
		return -1;
	}
	jpeg_create_decompress(&cinfo);
	ready = 1;
	jpeg_mem_src(&cinfo, src, len);
	if (jpeg_read_header(&cinfo, TRUE) != JPEG_HEADER_OK) {
		jpeg_destroy_decompress(&cinfo);
		return -1;
	}
	cinfo.out_color_space = JCS_RGB;
	jpeg_start_decompress(&cinfo);
	if ((int)cinfo.output_width != width ||
	    (int)cinfo.output_height != height ||
	    cinfo.output_components != 3) {
		jpeg_destroy_decompress(&cinfo);
		return -1;
	}
	for (y = 0; y < height; y++) {
		JSAMPROW row = dst + (size_t)y * (size_t)width * 3;

		if (jpeg_read_scanlines(&cinfo, &row, 1) != 1) {
			jpeg_destroy_decompress(&cinfo);
			return -1;
		}
	}
	jpeg_finish_decompress(&cinfo);
	jpeg_destroy_decompress(&cinfo);
	return 0;
}

static int
write_full(int fd, const uint8_t *buf, size_t n)
{
	while (n > 0) {
		ssize_t w = write(fd, buf, n);

		if (w < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (w == 0)
			return -1;
		buf += w;
		n -= (size_t)w;
	}
	return 0;
}

static void
cmd_grab(const char *path, int width, int height, uint32_t pixfmt, int fps)
{
	struct v4l2_format fmt;
	struct v4l2_streamparm parm;
	uint8_t *raw = NULL, *rgb = NULL;
	size_t rawsz, rgbsz, packed;
	int fd, bad = 0;
	char fc[5];

	if (!record_enabled()) {
		errx(1, "kern.video.record is 0; video(4) blanks frames. "
		    "Enable with: sysctl kern.video.record=1");
	}
	if ((width % 2) != 0 || (height % 2) != 0)
		errx(1, "frame size %dx%d is not even", width, height);
	fd = open_dev(path);
	require_capture(fd, path);

	memset(&fmt, 0, sizeof(fmt));
	fmt.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	fmt.fmt.pix.width = (uint32_t)width;
	fmt.fmt.pix.height = (uint32_t)height;
	fmt.fmt.pix.pixelformat = pixfmt;
	fmt.fmt.pix.field = V4L2_FIELD_ANY;
	if (ioctl(fd, VIDIOC_S_FMT, &fmt) < 0)
		err(1, "VIDIOC_S_FMT");
	if ((int)fmt.fmt.pix.width != width ||
	    (int)fmt.fmt.pix.height != height ||
	    fmt.fmt.pix.pixelformat != pixfmt) {
		fourcc_str(fmt.fmt.pix.pixelformat, fc);
		errx(1, "device offered %ux%u %.4s, wanted %dx%d",
		    fmt.fmt.pix.width, fmt.fmt.pix.height, fc, width, height);
	}

	memset(&parm, 0, sizeof(parm));
	parm.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	parm.parm.capture.timeperframe.numerator = 1;
	parm.parm.capture.timeperframe.denominator = (uint32_t)fps;
	if (ioctl(fd, VIDIOC_S_PARM, &parm) < 0)
		err(1, "VIDIOC_S_PARM");

	packed = (size_t)width * (size_t)height * 2;
	rawsz = fmt.fmt.pix.sizeimage;
	if (rawsz < packed)
		rawsz = packed;
	if (rawsz > 32 * 1024 * 1024)
		errx(1, "frame buffer %zu is unexpectedly large", rawsz);
	rgbsz = (size_t)width * (size_t)height * 3;
	raw = malloc(rawsz);
	rgb = malloc(rgbsz);
	if (raw == NULL || rgb == NULL)
		err(1, "malloc");

	while (!stop_flag) {
		ssize_t n = read(fd, raw, rawsz);

		if (n < 0) {
			if (errno == EINTR)
				continue;
			err(1, "read");
		}
		if (n == 0)
			break;
		if (pixfmt == V4L2_PIX_FMT_MJPEG) {
			if (n < 2 || raw[0] != 0xff || raw[1] != 0xd8 ||
			    mjpeg_to_rgb(raw, (unsigned long)n, rgb,
			    width, height) != 0) {
				if (++bad >= 8)
					errx(1, "could not decode MJPEG frame");
				continue;
			}
		} else {
			if ((size_t)n != packed) {
				if (++bad >= 8)
					errx(1, "short frame %zd, wanted %zu",
					    n, packed);
				continue;
			}
			yuyv_to_rgb(raw, rgb, width, height,
			    pixfmt == V4L2_PIX_FMT_UYVY);
		}
		bad = 0;
		if (write_full(STDOUT_FILENO, rgb, rgbsz) != 0) {
			if (errno == EPIPE || stop_flag)
				break;
			err(1, "write");
		}
	}
	free(raw);
	free(rgb);
	close(fd);
}

static void
usage(void)
{
	fprintf(stderr,
	    "usage: wcnab-obsd query <device>\n"
	    "       wcnab-obsd reset <device> [no-awb]\n"
	    "       wcnab-obsd grab <device> <width> <height> <YUYV|UYVY|MJPG> <fps>\n");
	exit(1);
}

int
main(int argc, char **argv)
{
	struct sigaction sa;
	const char *cmd, *path;

	if (argc < 3)
		usage();
	cmd = argv[1];
	path = argv[2];
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_stop;
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGPIPE, &sa, NULL);

	if (strcmp(cmd, "query") == 0 && argc == 3)
		cmd_query(path);
	else if (strcmp(cmd, "reset") == 0 && (argc == 3 || argc == 4)) {
		int no_awb = 0;

		if (argc == 4) {
			if (strcmp(argv[3], "no-awb") != 0)
				usage();
			no_awb = 1;
		}
		cmd_reset(path, no_awb);
	} else if (strcmp(cmd, "grab") == 0 && argc == 7) {
		const char *errstr;
		int width, height, fps;
		uint32_t pixfmt;

		width = strtonum(argv[3], 2, 10000, &errstr);
		if (errstr != NULL)
			errx(1, "width is %s", errstr);
		height = strtonum(argv[4], 2, 10000, &errstr);
		if (errstr != NULL)
			errx(1, "height is %s", errstr);
		fps = strtonum(argv[6], 1, 240, &errstr);
		if (errstr != NULL)
			errx(1, "fps is %s", errstr);
		if (fourcc_id(argv[5], &pixfmt) != 0)
			errx(1, "unknown pixel format %s", argv[5]);
		cmd_grab(path, width, height, pixfmt, fps);
	} else
		usage();
	return 0;
}
