"""Private CPR8 identifiers for the SCU200 LPDDR replay images."""

BASELINE = 0x80380880
TUNED = 0x80380980
FIXED = 0x80380A80
LABELS = {BASELINE: 'Drone 1', TUNED: 'Drone 2', FIXED: 'Drone 3'}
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
# The fixed image pins AV1 to Event and AV2 to Pilot at the same Q indices.
# A switchable simulation has a different profile_select and no fixed replay ID.
PROFILES[FIXED] = dict(PROFILES[TUNED], av2_spill_kib=96, av2_expanded_event_cutoff=2,
                       profile_select='fixed_av1_event_av2_pilot')


def profile_id(config):
    for tag, expected in PROFILES.items():
        if config == expected:
            return tag
    raise ValueError('Not a supported adaptive Q128 drone profile')
