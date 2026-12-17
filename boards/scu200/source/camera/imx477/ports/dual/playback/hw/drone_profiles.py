"""Private CPR8 identifiers for the two SCU200 LPDDR replay images."""

BASELINE = 0x80380880
TUNED = 0x80380980
LABELS = {BASELINE: 'Drone 1', TUNED: 'Drone 2'}
PROFILES = {
    BASELINE: dict(adaptive=True, av1_key_cutoff=96, av2_key_qindex=128, av2_spill_kib=32,
                   av2_rekey_incomplete=True, av2_key_pruning=False),
    TUNED: dict(adaptive=True, av1_key_cutoffs=[68, 134, 300], av1_diagonals=8,
                av1_anchor_kib=112, av1_chroma_deadzone=2, av1_round_ac=42,
                av1_quant_ac=788, av1_group_levels=True,
                av2_key_qindex=128, av2_spill_kib=32, av2_rekey_incomplete=True,
                av2_key_pruning=False, av2_low_ac_keep=5, av2_gain_shift=3,
                av2_key_ac_bias=1, av2_key_uv_deadzone=0),
}


def profile_id(config):
    for tag, expected in PROFILES.items():
        if config == expected:
            return tag
    raise ValueError('Not a supported adaptive Q128 drone profile')
