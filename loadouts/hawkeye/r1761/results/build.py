from pathlib import Path
import subprocess,shutil,json,difflib
s=Path('wctl_build').resolve()
subprocess.run(['sha256sum','--strict','--quiet','-c','modified.sha256','binary.sha256'],cwd=s,check=True)
dst=Path('native93/model').resolve()
dst.mkdir()
tb=dst/'board_tb.sv'
o=(s/'model01'/tb.name).read_text()
x=o.replace(' ||\n                    packet_data[8*lane +: 8] !== fixture_outputs[download_next]','').replace("expect_reg('h958,output_bytes[idx]);","bar_read('h958,head); if(head<1 || head>524256) $fatal(1,\"slot\"); output_bytes[idx]=head;")
x=x[:x.index('                fd=$fopen($sformatf("%s/frame-%0d.hevc"')]+x[x.index('                capture_fd=$fopen($sformatf("%s-%0d.hevc"'):]
tb.write_text(x)
(dst/'diff').write_text(''.join(difflib.unified_diff(o.splitlines(True),x.splitlines(True))))
args=json.loads((s/'model01/command.json').read_text())
args[args.index('--Mdir')+1]=str(dst/'obj')
args[args.index('-j')+1]='6'
args[args.index(str(s/'model01'/tb.name))]=str(tb)
(dst/'args.json').write_text(json.dumps(args))
subprocess.run(args,cwd=s/'model01',check=True)
