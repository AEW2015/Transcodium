"""Generate and exhaustively compare the six ProRes LEVEL book tables."""

BOOKS=((2,0,2),(1,0,1),(2,0,1),(0,0,1),(0,1,2),(0,2,3))
HEAD_BITS=8


def interval(book,prefix):
    last,order,exp=book
    if prefix<=last:
        return order,prefix<<order
    width=prefix+exp-last-1
    return width,(1<<width)-(1<<exp)+((last+1)<<order)


def codeword(book,value):
    for prefix in range(17):
        width,base=interval(book,prefix)
        suffix=value-base
        if 0<=suffix<(1<<width):
            return '0'*prefix+'1'+(f'{suffix:0{width}b}' if width else '')
    raise ValueError((book,value))


def group(value):
    return value if value<4 else 4 if value<8 else 5


def vectors():
    initial = '1000001000' + codeword((0, 0, 1), 1)
    for book, selector in zip(BOOKS, (0, 1, 2, 3, 4, 8), strict=True):
        start = initial + codeword((1, 0, 1), selector) + '0' + codeword((2, 0, 1), 1)
        for value in (*range(18), 31, 63):
            yield 0, start + codeword(book, value) + str(value % 2)
    start = initial + codeword((1, 0, 1), 8) + '0' + codeword((2, 0, 1), 1)
    for tail in (*range(16), *range((1 << 18) - 8, 1 << 18)):
        yield 4, start + '0' * 16 + '1' + f'{tail:018b}' + '0'
    yield 3, start + '0' * 22


def classify(original):
    rows=[[] for _ in range(5)]
    tables={}
    for book in BOOKS:
        last,order,exp=book
        checked=[5]*(1<<HEAD_BITS)
        book_id=f'{last:02b}_{order:02b}_{exp:02b}'
        for value in range(8):
            bits=codeword(book,value)
            assert len(bits)<=HEAD_BITS,(book,value,bits)
            rows[group(value)].append(f"{HEAD_BITS+6}'b{book_id}_{bits.ljust(HEAD_BITS,'?')}")
            begin=int(bits.ljust(HEAD_BITS,'0'),2)
            end=int(bits.ljust(HEAD_BITS,'1'),2)
            for head in range(begin,end+1):
                assert checked[head]==5,(book,value,bits,head)
                checked[head]=group(value)
        tables[book]=checked
    legitimate=0; oversized=0
    for book, table in tables.items():
        for prefix in range(17):
            width,base=interval(book,prefix)
            if width>17:
                oversized+=1<<width
                continue
            for tail in range(1<<width):
                symbol=base+tail
                assert 0<=symbol<1<<18,(book,prefix,width,symbol)
                prefix_length=prefix+1+width
                bits=(1<<width)+tail
                if prefix_length>=HEAD_BITS:
                    heads=[bits>>(prefix_length-HEAD_BITS)]
                else:
                    first=bits<<(HEAD_BITS-prefix_length)
                    heads=range(first,first+(1<<(HEAD_BITS-prefix_length)))
                assert all(table[head]==group(symbol) for head in heads),(book,prefix,tail)
                legitimate+=1
    lines=['    function automatic codebook_t next_level_prefix_table(input logic [1:0] book_last,',
           '                                                         input logic [1:0] book_order, book_exp,',
           '                                                         input logic [7:0] head);',
           '        // The six LEVEL books can code the eight adapting values in at',
           '        // most eight bits before the sign. Large codes select the last book.',
           '        // Over-wide tokens are rejected by the existing retirement check.',
           '        unique casez ({book_last, book_order, book_exp, head})']
    for index, patterns in enumerate(rows):
        for first in range(0,len(patterns),3):
            final=first+3>=len(patterns)
            suffix=f': next_level_prefix_table = book({", ".join(map(str,(*BOOKS[index],1)))});' if final else ','
            lines.append('            '+', '.join(patterns[first:first+3])+suffix)
    lines+=['            default: next_level_prefix_table = book(0, 2, 3, 1);',
            '        endcase','    endfunction','']
    begin='    always_comb begin\n        prefix = 5\'d17;'
    assert original.count(begin)==1
    delta='\n'.join(lines)+'\n'
    modified=original.replace(begin,delta+begin)
    old='                            level_table <= next_level_table(decoded_symbol);'
    new='''                            level_table <= next_level_prefix_table(rice_last, rice_order[1:0],
                                                                   exp_order[1:0], reservoir[63:56]);'''
    assert modified.count(old)==1
    modified=modified.replace(old,new)
    assert legitimate == 819193
    return modified, legitimate, oversized
