// Injected into a temporary copy of the one-tile libaom reference by refresh.py.
// The clock ledger approximates the matching RTL credit thresholds. It is not
// a timing simulation. Worker execution overlaps the last plane's entropy work.
typedef struct {
    int credit, min_credit, pending, last_plane, full_key, frame, budget, cycles;
    int mixed[3], full[3], nz, scan_positions, nonempty_rows;
} Ledger;

static int maximum(int x, int y) { return x > y ? x : y; }

static void charge(Ledger *l, int clocks) {
    l->cycles += clocks;
    l->credit = maximum(l->credit - clocks, l->min_credit);
    l->pending = maximum(l->pending - clocks, 0);
}

static int choose_transform(Ledger *l, int i, int plane, int16_t *residual, int n)
{
    if (plane == 0) {
        l->credit = !i ? 10000 : l->credit + l->budget;
        if (l->credit > 16383) l->credit = 16383;
        // A 128x64 region holds 384 32-byte beats. Fetch source and LAST
        // (inter only), then evict reconstruction. Include three setup clocks
        // per 16-beat burst. Charge a region once per 32 coding units.
        if (i % 32 == 0) charge(l, (l->frame ? 3 : 2) * (384 + 24*3));
        charge(l,3);
    }
    // Five clocks of plane control, row request, response and 8-wide loading,
    // one additional registered memory read clock per row, two classifier ticks.
    charge(l,5+n*((n==16 ? 4 : 3)+1)+2);
    int sum = 0, mixed = 0, strength = 0;
    for (int j=0; j<n*n; j++) {
        const int d = residual[j] - residual[0];
        sum += residual[j];
        mixed |= d != 0;
        int priority = 0;
        for (int edge=4; edge<=32; edge*=2) priority += d < -edge || d >= edge;
        strength = maximum(strength,priority);
    }
    const int need = !plane ? 9000-1800*strength : (strength==4 ? 10500 : 12500);
    const int full = mixed && ((!l->frame && l->full_key) || l->credit >= need);
    l->mixed[plane] += mixed;
    l->full[plane] += full;
    if (!full) {
        const int mean = (sum + n*n/2) >> (n==16 ? 8 : 6);
        for (int j=0; j<n*n; j++) residual[j] = mean;
    }
    return full;
}

static void retire_plane(Ledger *l, int n, const int32_t *levels, int full, int symbols)
{
    const int16_t *scan = get_scan(n==16 ? TX_16X16 : TX_8X8, DCT_DCT)->scan;
    int eob=0, nz=0;
    unsigned rows_with_ac = 0;
    for (int k=0; k<n*n; k++) if (levels[scan[k]]) {
        ++nz;
        eob = k+1;
        // libaom stores [column][row]. Only a nonzero horizontal AC
        // coefficient needs the additional row-loading clocks.
        if (scan[k] >= n) rows_with_ac |= 1u << (scan[k] % n);
    }
    const int row_count = __builtin_popcount(rows_with_ac);
    l->nz += nz;
    l->scan_positions += eob;
    l->nonempty_rows += row_count;
    // Measured worker clocks already include LOAD, the two check ticks and
    // pixel/level retirement. Block entropy may remain busy at the first row.
    const int total = n==16 ? (full ? 789 : 150) : (full ? 405 : 54);
    const int remaining = total - n*(n==16 ? 4 : 3) - 2;
    const int output = n*(n/4+1);
    charge(l, remaining - output + n/4);
    charge(l, l->pending);
    charge(l, output - n/4 + (n-1)*row_count);
    // Approximate fastentropy measurements. Account for nonzero signs,
    // the base walk and forward sign walk, then extra range/Golomb symbols.
    l->pending = 3;
    if (eob == 1) l->pending += 14 + 4*(symbols-4);
    if (eob > 1) l->pending += 13*eob + 4*nz + 2 + 4*(symbols-2-eob-nz);
    if (n==8 && l->last_plane) charge(l,l->pending);
}
