"""Stage the registered result pop on a private copy of reviewed LPC7 RTL."""
import argparse
from hashlib import sha256
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
NAME='lpc7_encode.sv'
BASE={'internal':'7928a3105a197bc4c636ca2b26399f8a2e600786b0a15e43767b23853b0ee29e',
      'ddr':'10cfbd300caa8856bdffdfe9d4caa3496dd9b177cb1915d1c0cdf0d413ad12bd'}
CDC='a57d571601b8a0d67bc357f30fac71d77df19881e3f61bd06489ff1964e64011'

def digest(data): return sha256(data).hexdigest()

def sub(text,before,after):
    if text.count(before)!=1:
        raise ValueError(f'Expected exactly one occurrence of {before!r}')
    return text.replace(before,after)

def render(data):
    if digest(data) not in BASE.values(): raise ValueError('Unexpected LPC7 baseline')
    text=data.decode()
    text=sub(text,'''    // The lower DWORD is already accepted when high_word is set.
    // The last upper DWORD clears it before the envelope begins padding.
    assign tail_ready = busy && !fault && out_ready && high_word;''',
    '''    // The low DWORD handshake saves the upper half locally and
    // schedules exactly one FIFO pop on the next DMA edge. Keep the
    // saved upper half through any downstream stalls on that edge.
    logic [31:0] saved_high;
    logic saved_last;
    always_ff @(posedge cam_clk) begin
        if (!reset_n || clear || camera_abort)
            tail_ready <= 0;
        else
            tail_ready <= take && !payload_end && !high_word;
        // Preload while low to keep output_ready off the 33 data enables.
        if (!high_word) begin
            saved_high <= tail_data[63:32];
            saved_last <= tail_last;
        end
    end''')
    text=sub(text,'(payload_end || tail_valid);',
             '(payload_end || (high_word ? fifo_reset_n : tail_valid));')
    text=sub(text,'high_word ? tail_data[63:32] : tail_data[31:0]',
                  'high_word ? saved_high : tail_data[31:0]')
    text=sub(text,'if (high_word && tail_last) begin','if (high_word && saved_last) begin')
    text=sub(text,'&& !(high_word && tail_last))','&& !(high_word && saved_last))')
    return text.encode()

def apply(directory):
    directory=Path(directory).resolve()
    path=directory/NAME
    if path.is_symlink() or (HERE not in directory.parents and any(
        (ROOT/n) in (directory,*directory.parents) for n in 'ABCDEFGHIJK')):
        raise ValueError('Use a private staging directory outside active builds')
    if digest((directory/'result_cdc.sv').read_bytes())!=CDC:
        raise ValueError('Unexpected result CDC')
    result=render(path.read_bytes())
    tmp=directory/'.lpc7-pop.tmp'
    with tmp.open('xb') as f: f.write(result)
    tmp.replace(path)
    return digest(result)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('rtl_directory')
    print(apply(p.parse_args().rtl_directory))
