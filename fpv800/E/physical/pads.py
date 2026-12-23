"""Validate board pin names, locations, buffer type, bank and differential pairs."""
import csv,re
from stage import TEST,require

PAIRS={'AB19':'AB18','AA13':'AB13','AF4':'AF3','AF6':'AF5','AF10':'AF9','AF12':'AF11'}


def verify(path,issues,complete=False):
    body=path.read_text()
    ports=body.split('Pinout by Port Name:')[1].split('Vccio by Bank:')[0]
    pins={}
    for raw in ports.splitlines():
        if not raw.startswith('|') or 'Port Name' in raw:continue
        name,pin,buf,site,properties=map(str.strip,raw.split('|')[1:6])
        if '/' not in pin:continue
        ball,bank=pin.split('/')
        require(name not in pins,'duplicate pin '+name)
        pins[name]=dict(ball=ball,bank=bank,buffer=buf,site=site,props=dict(re.findall(r'(\w+):([^ ]+)',properties)))
    _,vccio=body.split('Vccio by Bank:')
    banks=dict(re.findall(r'^\|\s*(\d+)\s*\|\s*([.\d]+)V\s*\|',vccio.split('Vref by Bank:')[0],re.M))
    if banks!={'0':'3.3','1':'3.3','3':'1.1','4':'1.1','6':'3.3'}:issues.append('Unexpected Vccio bank assignment')
    with (TEST/'lesson_0/lpddr4_expected_pins.csv').open() as f:expected=list(csv.DictReader(f))
    attributes={}
    for row in expected:
        name=row['port']
        pin=pins[name]
        bank='3' if name.startswith(('ddr_dq','ddr_dmi')) else '4'
        io=row['required_iotype']
        if (pin['ball']!=row['expected_ball'] or pin['bank']!=bank or not pin['buffer'].startswith(io)
            or pin['props'].get('IO_TYPE')!=io):
            issues.append('DDR pin mismatch '+name)
        if name.startswith(('ddr_dq','ddr_dmi')):
            attrs=tuple(pin['props'].get(k) for k in ('DRIVE','SLEWRATE','TERMINATION'))
            attributes.setdefault('/'.join(map(str,attrs)),[]).append(name)
            if pin['buffer']!=io+'_BIDI':issues.append('Bidirectional data port '+name)
        elif name!='ddr_100mhz_i':
            fast=complete and name.startswith(('ddr_ck_o','ddr_cs_o'))
            if (pin['props'].get('DRIVE')!='8mA' or pin['props'].get('SLEWRATE')!=('FAST' if fast else 'MED')
                or pin['buffer']!=io+'_OUT'):
                issues.append('DDR control pad attributes '+name)
        elif pin['buffer']!='LVSTLD_I_IN':issues.append('DDR reference input')
    for setting,names in attributes.items():
        if not re.fullmatch('8mA/FAST/60(?:ohm|OHM)?',setting):
            issues.append(f'{len(names)} DDR data pads have {setting}, expected 8mA/FAST/60 ohm')
    for name,ball in {'button_reset_n':'M3','perst_n':'U23','osc_125':'P24','link_led_n':'R5'}.items():
        if pins[name]['ball']!=ball or not pins[name]['buffer'].startswith('LVCMOS33'):
            issues.append('Board control pin '+name)
    # Fixed SDQ0 bridge LUT and physical locations shared by the archived
    # x4 builds. Check both lane order and differential polarity.
    pcie={'refclk_p':('F20','SDQ0_REFCLKP','HSI'),'refclk_n':('E20','SDQ0_REFCLKN','HSI')}
    for port,site,kind,balls in [
            ('rx_p','RXDP','HSI','G24 E24 C24 C21'),
            ('rx_n','RXDN','HSI','G25 D25 B23 C22'),
            ('tx_p','TXDP','HSO','F26 C26 A25 A22'),
            ('tx_n','TXDN','HSO','E26 B26 A24 A21'),
            ('rext','REXT','AIO','E21 G20 D19 C18'),
            ('refret','REFRET','AIO','E22 G21 E19 D18')]:
        for lane,ball in enumerate(balls.split()):
            pcie[f'{port}[{lane}]']=(ball,f'SD{lane}_{site}',kind)
    for name,(ball,site,kind) in pcie.items():
        pin=pins[name]
        if (pin['ball'],pin['site'],pin['buffer'],pin['bank'])!=(ball,site,kind,'80'):
            issues.append('PCIe pad '+name)
    by_ball={}
    for line in body.split('Pinout by Pin Number:')[1].splitlines():
        if re.match(r'^\|\s*[A-Z]+\d+/',line):
            number,label,pref,buf,site,*other=map(str.strip,line.split('|')[1:])
            ball,bank=number.split('/')
            by_ball[ball]=dict(label=label,buf=buf,site=site,bank=bank)
    pairs={}
    for top,bottom in PAIRS.items():
        pos=by_ball[top]
        neg=by_ball[bottom]
        pairs[top]=dict(pos=pos,neg=neg,companion=bottom)
        if (pos['bank']!=neg['bank'] or pos['site'][:-1]!=neg['site'][:-1]
            or neg['label']!=pos['label'][:-1]+'-' or not pos['label'].endswith('+') or 'LVSTLD' not in neg['buf']):
            issues.append(f'Companion pin {top}/{bottom}')
    return dict(banks=banks,pairs=pairs,data_attributes=attributes,pcie_ports=len(pcie),ports={k:pins[k] for k in pins if k.startswith('ddr_')})
