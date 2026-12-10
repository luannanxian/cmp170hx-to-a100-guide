/*
 * Standalone offline generator for A100 80GB PCIe (92.00.A0.00.03) in-memory
 * romOverride payloads (ovr_00.bin .. ovr_05.bin, 144 bytes total).
 *
 * Build against Zagitta/gpu-unlock's kernel/gpu_unlock/vbios.c:
 *   gcc -O2 -Wall -Wextra -I/path/to/gpu-unlock/kernel/gpu_unlock \
 *       -o gen_ovr scripts/gen_ovr.c /path/to/gpu-unlock/kernel/gpu_unlock/vbios.c
 *
 * Usage:
 *   ./gen_ovr A100_80GB_PCIe_P1001_SKU230_92.00.A0.00.03_full_spi.rom \
 *             /lib/firmware/nvidia/a100-overrides
 *
 * Output records (each carries a 5-byte VBIOS version guard 92 00 a0 00 03):
 *   ovr_00.bin / ovr_01.bin : TGP range 100 W .. 300 W + checksum
 *   ovr_02.bin / ovr_03.bin : GPC VF clock offset -1000 .. +1000 MHz + checksum
 *   ovr_04.bin / ovr_05.bin : GA100 P8 idle state (210 MHz floor) + checksum
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "vbios.h"

static void write_bin(const char *path, const u8 *buf, size_t len) {
    FILE *f = fopen(path, "wb");
    if (!f) {
        perror(path);
        exit(1);
    }
    if (fwrite(buf, 1, len, f) != len) {
        perror("fwrite");
        exit(1);
    }
    fclose(f);
    printf("wrote %s (%zu bytes):", path, len);
    for (size_t i = 0; i < len; i++) {
        printf(" %02x", buf[i]);
    }
    printf("\n");
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s <92.00.A0.00.03.rom> <outdir>\n", argv[0]);
        return 1;
    }

    FILE *f = fopen(argv[1], "rb");
    if (!f) {
        perror(argv[1]);
        return 1;
    }
    if (fseek(f, 0, SEEK_END) != 0) {
        perror("fseek");
        return 1;
    }
    long sz = ftell(f);
    if (sz <= 0) {
        fprintf(stderr, "invalid ROM size: %ld\n", sz);
        return 1;
    }
    rewind(f);

    u8 *rom = malloc((size_t)sz);
    if (!rom || fread(rom, 1, (size_t)sz, f) != (size_t)sz) {
        perror("read");
        return 1;
    }
    fclose(f);

    u8 pwr_rec[22], pwr_chk[11];
    u8 gpc_rec[14], gpc_chk[11];
    u8 p8_rec[75],  p8_chk[11];
    int rc;

    rc = gpu_unlock_vbios_power_overrides(rom, (size_t)sz, 100000, 300000, pwr_rec, pwr_chk);
    printf("power_overrides rc=%d\n", rc);
    if (rc != 0) return 2;

    rc = gpu_unlock_vbios_gpc_offset_overrides(rom, (size_t)sz, 1000, gpc_rec, gpc_chk);
    printf("gpc_offset_overrides rc=%d\n", rc);
    if (rc != 0) return 3;

    rc = gpu_unlock_vbios_p8_overrides(rom, (size_t)sz, 210, p8_rec, p8_chk);
    printf("p8_overrides rc=%d\n", rc);
    if (rc != 0) return 4;

    char path[512];
    snprintf(path, sizeof(path), "%s/ovr_00.bin", argv[2]); write_bin(path, pwr_rec, sizeof(pwr_rec));
    snprintf(path, sizeof(path), "%s/ovr_01.bin", argv[2]); write_bin(path, pwr_chk, sizeof(pwr_chk));
    snprintf(path, sizeof(path), "%s/ovr_02.bin", argv[2]); write_bin(path, gpc_rec, sizeof(gpc_rec));
    snprintf(path, sizeof(path), "%s/ovr_03.bin", argv[2]); write_bin(path, gpc_chk, sizeof(gpc_chk));
    snprintf(path, sizeof(path), "%s/ovr_04.bin", argv[2]); write_bin(path, p8_rec,  sizeof(p8_rec));
    snprintf(path, sizeof(path), "%s/ovr_05.bin", argv[2]); write_bin(path, p8_chk,  sizeof(p8_chk));

    free(rom);
    return 0;
}
