"""Header-only UV delta for a single test process. Encoding stays in RTL."""
import av2_packet as header
import cam8, dual_capture

def bits(raw):
    return ''.join(f'{b:08b}' for b in raw)

def install(delta):
    if delta not in (8,24):
        raise ValueError('Unsupported chroma offset')
    orig=cam8.packet_for_profile
    # Fixed v1.0.0 sequence from the AC profile. Keep equal_ac_dc_q=1 and
    # separate_uv_delta_q=0. The +8 offset fits in the sequence base field.
    # The +24 offset uses the optional su(7) in every picture instead.
    seq=header._sequence(ac=True)
    payload=bits(seq[2:])
    if seq[:2]!=bytes((22,4)) or payload[138:]!='000011011100000001001010000100':
        raise ValueError('AC sequence layout changed')
    field='111110' if delta==8 else '101111'
    seq=header._obu(1,header._align(payload[:143]+field+payload[149:]))
    def packet(tile,index,profile):
        if profile!=cam8.PROFILE_DETAIL:
            return orig(tile,index,profile)
        data=header._frame(index,motion=True,adaptive=True,key_qindex=128)
        if delta==24:
            raw=bits(data)
            end=35 if index else 23
            if raw[end-9:end]!='010000000':
                raise ValueError('Expected adaptive Q128')
            data=header._align(raw[:end]+'1'+f'{delta:07b}'+raw[end:])
        return header._obu(2,b'')+(b'' if index else seq)+header._obu(7 if index else 4,data+tile)
    cam8.packet_for_profile=packet
    dual_capture.packet_for_profile=packet
