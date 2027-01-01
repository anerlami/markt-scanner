import json, sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import importlib.util
spec = importlib.util.spec_from_file_location('sd', os.path.join(HERE, 'scanner_data.py')); sd = importlib.util.module_from_spec(spec); spec.loader.exec_module(sd)
j = json.load(open(os.path.join(HERE, 'scanner_data.json')))
rr = lambda x, n=2: None if x is None else round(x * 10 ** n) / 10 ** n
out = []
for m in j['markets']:
    k = m['kind']
    f = lambda v: None if v is None else sd.fmt(v, k)
    s = m['h12h1']
    h = dict(state=s['state'], dir=s['dir'], notes=s['notes'], monday_block=s['monday_block'], monday_entry=s.get('monday_entry', False),
             kms=s.get('kms'), sweep_time=s.get('sweep_time'), sweep_level_name=s.get('sweep_level_name'), sweep_level=f(s.get('sweep_level')),
             sweep_extreme=f(s.get('sweep_extreme')), msb_time=s.get('msb_time'), msb_level=f(s.get('msb_level')),
             zone_lo=f(s.get('zone_lo')), zone_hi=f(s.get('zone_hi')), entry=f(s.get('entry')), sl=f(s.get('sl')), tp1=f(s.get('tp1')), tp2=f(s.get('tp2')),
             steps=s['steps'], dist_entry_pct=rr(s.get('dist_entry_pct')), entry_time=s.get('entry_time'), tp1_hit=s.get('tp1_hit'), age_h12=s.get('age_h12'), source=s.get('source'), setup_type=s.get('setup_type'), sweep_type=s.get('sweep_type'), last_alert_time=s.get('last_alert_time'), entry_source=s.get('entry_source'), last_trade=s.get('last_trade'))
    out.append(dict(
        id=m['id'], name=m['name'], tv=m['tv'], proxy=m['proxy'], kind=k, rank=m['rank'],
        price=m['price_h1_fmt'], score=m['score'], signal=m['signal'], direction=m['direction'], reasons=m['reasons'],
        engines=m['engines'], freshness=m['freshness'], age_h=m['age_h'], atr_ratio=m['atr_ratio'], extension_atr=m['extension_atr'],
        vol_ratio=m['vol_ratio'],
        alert=None if not m['alert'] else dict(label=m['alert']['label'], status=m['alert']['status'], dist_pct=rr(m['alert']['dist_pct']), dist_atr=rr(m['alert']['dist_atr']), ref_note=m['alert'].get('ref_note')),
        spark=m.get('chart', {}).get('close', m['spark'][-30:]),
        chart=dict(start=m['chart']['start'], end=m['chart']['end'], ema50=m['chart']['ema50'], up=m['chart']['up'], lo=m['chart']['lo'], entry=m['h12h1'].get('entry'), sl=m['h12h1'].get('sl'), tp1=m['h12h1'].get('tp1'), tp2=m['h12h1'].get('tp2'), msb=m['h12h1'].get('msb_level')),
        h4=dict(rsi=rr(m['h4']['rsi'],1), roc10=rr(m['h4']['roc10']), atr_pct=rr(m['h4']['atr_pct']), don_pos=rr(m['h4']['don_pos']*100,0), don_break=m['h4']['don_break']),
        d1=dict(rsi=rr(m['d1']['rsi'],1), roc10=rr(m['d1']['roc10'])),
        trace=m['trace'], h12=h))
txt = json.dumps(dict(stand=j['stand'], **({'generated_at': j['generated_at']} if j.get('generated_at') else {}), markets=out), ensure_ascii=False, separators=(',', ':'))
open(os.path.join(HERE, 'embed.json'), 'w').write(txt)
print(len(txt), j['stand'])
