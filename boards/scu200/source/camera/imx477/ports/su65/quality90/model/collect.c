/* Added before reconstruct_block in the pinned single-tile oracle by sweep.py. */
static int ycap, ccap, dead, row_first, avg;
static FILE *dump;

typedef struct {
    int eob[257], nz, nonempty, syms;
} Counts;

static void count_block(Counts *s, const int32_t *levels, int n, int syms, int frame, int block)
{
    const int16_t *zig = get_scan(n == 16 ? TX_16X16 : TX_8X8, DCT_DCT)->scan;
    int eob = 0;
    for (int i = 0; i < (n == 16 ? ycap : ccap); i++)
        if (levels[zig[i]]) { eob = i + 1; s->nz++; }
    s->eob[eob]++;
    s->nonempty += eob > 0;
    s->syms += syms;
    if (dump && frame < 3 && block < 256)
        for (int row = 0; row < n; row++)
            for (int col = 0; col < n; col++)
                fprintf(dump, "%d\n", levels[col*n+row]);
}

static void report(int frame, unsigned bytes, Counts *c, int *symbols)
{
    printf("TRACE %d %u", frame, bytes);
    for (int i = 0; i < 2; i++) {
        printf(" %d %d %d", c[i].syms, c[i].nz, c[i].nonempty);
        for (int k = 0; k <= (i ? ccap : ycap); k++) printf(" %d", c[i].eob[k]);
    }
    for (int k = 0; k <= 32; k++) printf(" %d", symbols[k]);
    printf("\n");
}
