/* Direct libaom realtime control with optional single-slot LAST prediction. */
#include <aom/aom_encoder.h>
#include <aom/aomcx.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { WIDTH = 1920, HEIGHT = 1080, PICTURES = 135 };

static void check(aom_codec_ctx_t *codec, aom_codec_err_t status, const char *operation) {
    if (status != AOM_CODEC_OK) {
        const char *detail = aom_codec_error_detail(codec);
        fprintf(stderr, "%s: %s (%s)\n", operation, aom_codec_error(codec),
                detail ? detail : aom_codec_err_to_string(status));
        exit(EXIT_FAILURE);
    }
}

static FILE *open_file(const char *path, const char *mode) {
    FILE *stream = fopen(path, mode);
    if (!stream) {
        perror(path);
        exit(EXIT_FAILURE);
    }
    return stream;
}

static int read_plane(FILE *input, unsigned char *plane, int stride, int width, int lines) {
    for (int row = 0; row < lines; ++row) {
        if (fread(plane + row * stride, 1, width, input) != (size_t)width) return 0;
    }
    return 1;
}

static int dump_packets(aom_codec_ctx_t *codec, FILE *output, int *keyframes) {
    aom_codec_iter_t iterator = NULL;
    const aom_codec_cx_pkt_t *packet;
    int emitted = 0;
    while ((packet = aom_codec_get_cx_data(codec, &iterator)) != NULL) {
        if (packet->kind == AOM_CODEC_CX_FRAME_PKT) {
            size_t bytes = packet->data.frame.sz;
            if (fwrite(packet->data.frame.buf, 1, bytes, output) != bytes) {
                perror("write OBU");
                exit(EXIT_FAILURE);
            }
            ++emitted;
            *keyframes += !!(packet->data.frame.flags & AOM_FRAME_IS_KEY);
        }
    }
    return emitted;
}

int main(int argc, char **argv) {
    if (argc != 5 || (strcmp(argv[4], "last") && strcmp(argv[4], "default"))) {
        fprintf(stderr, "usage: %s input.i420 output.obu target_kbps last|default\n", argv[0]);
        return EXIT_FAILURE;
    }
    char *end;
    errno = 0;
    const long kbps = strtol(argv[3], &end, 10);
    if (errno || *end || kbps < 1 || kbps > 50000) return EXIT_FAILURE;
    const int last_only = !strcmp(argv[4], "last");
    FILE *input = open_file(argv[1], "rb");
    FILE *output = open_file(argv[2], "wb");
    aom_codec_ctx_t codec = {0};
    aom_codec_enc_cfg_t cfg;
    aom_codec_iface_t *encoder = aom_codec_av1_cx();
    check(&codec, aom_codec_enc_config_default(encoder, &cfg, AOM_USAGE_REALTIME), "encoder config");
    cfg.g_w = WIDTH;
    cfg.g_h = HEIGHT;
    cfg.g_timebase = (struct aom_rational){1001, 30000};
    cfg.g_threads = 1;
    cfg.g_lag_in_frames = 0;
    cfg.rc_end_usage = AOM_VBR;
    cfg.rc_target_bitrate = (unsigned int)kbps;
    cfg.kf_mode = AOM_KF_DISABLED;
    cfg.kf_max_dist = PICTURES;
    check(&codec, aom_codec_enc_init(&codec, encoder, &cfg, 0), "initialize");
    check(&codec, aom_codec_control(&codec, AOME_SET_CPUUSED, 8), "speed");
    check(&codec, aom_codec_control(&codec, AV1E_SET_ROW_MT, 0), "row threads");
    check(&codec, aom_codec_control(&codec, AV1E_SET_TILE_COLUMNS, 1), "tiles");
    check(&codec, aom_codec_control(&codec, AV1E_SET_COLOR_PRIMARIES, AOM_CICP_CP_BT_709), "primaries");
    check(&codec, aom_codec_control(&codec, AV1E_SET_MATRIX_COEFFICIENTS, AOM_CICP_MC_BT_709), "color matrix");
    check(&codec, aom_codec_control(&codec, AV1E_SET_COLOR_RANGE, AOM_CR_STUDIO_RANGE), "color range");
    if (last_only) {
        aom_svc_ref_frame_config_t refs = {.reference = {1}, .ref_idx = {0}, .refresh = {1}};
        aom_svc_ref_frame_comp_pred_t compound = {.use_comp_pred = {0}};
        check(&codec, aom_codec_control(&codec, AV1E_SET_SVC_REF_FRAME_CONFIG, &refs), "LAST slot");
        check(&codec, aom_codec_control(&codec, AV1E_SET_SVC_REF_FRAME_COMP_PRED, &compound), "compound disabled");
    }

    aom_image_t image;
    if (!aom_img_alloc(&image, AOM_IMG_FMT_I420, WIDTH, HEIGHT, 32)) {
        fputs("aom_img_alloc failed\n", stderr);
        return EXIT_FAILURE;
    }
    int emitted = 0, keyframes = 0;
    for (int frame = 0; frame < PICTURES; ++frame) {
        for (int plane = 0; plane < 3; ++plane) {
            if (!read_plane(input, image.planes[plane], image.stride[plane],
                            WIDTH >> (plane != 0), HEIGHT >> (plane != 0))) {
                fprintf(stderr, "short input at picture %d\n", frame);
                return EXIT_FAILURE;
            }
        }
        check(&codec, aom_codec_encode(&codec, &image, frame, 1, 0), "encode");
        emitted += dump_packets(&codec, output, &keyframes);
    }
    if (fgetc(input) != EOF) {
        fputs("source exceeded requested 135 pictures\n", stderr);
        return EXIT_FAILURE;
    }
    for (;;) {
        check(&codec, aom_codec_encode(&codec, NULL, PICTURES, 1, 0), "flush");
        int remaining = dump_packets(&codec, output, &keyframes);
        if (!remaining) break;
        emitted += remaining;
    }
    check(&codec, aom_codec_destroy(&codec), "destroy");
    aom_img_free(&image);
    fclose(input);
    if (fclose(output) || emitted != PICTURES || keyframes != 1) {
        fprintf(stderr, "unexpected picture/GOP count %d/%d\n", emitted, keyframes);
        return EXIT_FAILURE;
    }
    printf("libaom=%s frames=%d keyframes=%d policy=%s\n", aom_codec_version_str(), emitted, keyframes, argv[4]);
    return EXIT_SUCCESS;
}
