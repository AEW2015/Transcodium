"""Derive a multi-frame testbench from Transcodium's requester-level regression."""
from stage import here,base
s=(base/'tests/quad_sim.cpp').read_text()
s=s.replace('    void run() {\n        expect(1, 0);', '''    uint64_t fid=0;
    void run(uint64_t id, bool first_run) {
        unsigned start_ticks = ticks;
        fid=id;
        reads=writes=returned=left=fence=reordered=stalls=0;
        got_fence=false;
        result.clear();
        pending.fill(-1);
        if(first_run) {
        expect(1, 0);''')
s=s.replace('        put(12,','        }\n        put(12,')
s=s.replace('0xffff0000','uint32_t(fid)').replace('0x34567890','uint32_t(fid >> 32)')
s=s.replace('result[footer+5] != 15','result[footer+5] != 1').replace('0x37515642','0x41383030').replace('0x78707860','160')
s=s.replace('if (bytes == 0 || bytes > 4*RESULT', 'if ((bytes == 0) != (lane != 0) || bytes > 4*RESULT')
s=s.replace('PASS frame 0', 'PASS frame %llx').replace('ticks, reordered, stalls);','(unsigned long long)fid, ticks-start_ticks, reordered, stalls);')
s=s.replace('if (argc != 3)','if (argc < 4 || argc % 3 != 1)').replace('INPUT_TILED OUTPUT_ENVELOPE','INPUT_TILED OUTPUT_ENVELOPE FRAME_ID ...')
s=s.replace('    b.run();\n    b.save(argv[2]);','''    for (int i=1; i<argc; i+=3) {
        if(i>1) b.input=read_frame(argv[i]);
        b.run(strtoull(argv[i+2],nullptr,0),i==1);
        b.save(argv[i+1]);
    }''')
s=s.replace('60000000','300000000')
(here/'build/requester.cpp').write_text(s)
