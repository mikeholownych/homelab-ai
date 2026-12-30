import sys,json,copy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from canonical import digest
from contract import verify_contract, preimage
base={'format':'EC-1-byte-inventory-v2','protocol_version':'1.0.0','digest_algorithm':'sha256',
      'provider_source_commit':'a'*40,
      'files':[{'path':p,'bytes':10,'sha256':'b'*64} for p in ['a','b','c']],
      'schemas':['a'],'operations':{'submit':'a'},'fixtures':[{'path':'b','scenario':'é😀'}],
      'canonical_vectors':'c','receipt_vector':'c','adrs':[]}
vectors=[]
def add(name,body,valid=True,pin=None,raw=None):
 m=copy.deepcopy(body)
 try: m['digest']=digest(m)
 except ValueError: m['digest']='sha256:'+'0'*64
 if raw is None: raw=json.dumps(m,ensure_ascii=False)
 v={'name':name,'raw':raw,'expected':m['digest'] if valid else None}
 if pin is not None:v['pin']=pin
 vectors.append(v)
add('base',base)
add('property order',dict(reversed(list(base.items()))))
add('numeric representation',base)
vectors[-1]['raw']=vectors[-1]['raw'].replace('"bytes": 10','"bytes": 1e1')
unicode_paths=copy.deepcopy(base)
unicode_paths['files'] += [{'path':p,'bytes':1,'sha256':'c'*64} for p in ['\U00010000','\ue000']]
add('unicode path ordering',unicode_paths)
for name,change in [
 ('version',lambda m:m.update(protocol_version='1.0.1')),
 ('operation',lambda m:m['operations'].update(cancel='a')),
 ('schemas',lambda m:m['schemas'].append('b')),
 ('file digest',lambda m:m['files'][0].update(sha256='c'*64)),
 ('file length',lambda m:m['files'][0].update(bytes=11)),
 ('normative metadata',lambda m:m.update(provider_source_commit='d'*40)),
 ('unicode',lambda m:m['fixtures'][0].update(scenario='e\u0301😀')),
]:
 m=copy.deepcopy(base);change(m);add(name,m)
for name,change in [('file order',lambda m:m['files'].reverse()),
                    ('missing',lambda m:m.pop('operations')),
                    ('unexpected metadata',lambda m:m.update(published_at='today')),
                    ('schema',lambda m:m.update(format='unsupported')),
                    ('unsafe number',lambda m:m['files'][0].update(bytes=9007199254740992)),
                    ('fractional number',lambda m:m['files'][0].update(bytes=1.5))]:
 m=copy.deepcopy(base);change(m);add(name,m,False)
add('obsolete pin',base,False,pin='sha256:'+'0'*64)
m={**base,'digest':'sha256:'+'0'*64}
add('digest exclusion and tamper',base,False,raw=json.dumps(m))
raw=vectors[0]['raw'].replace('"format":','"format":"bad","format":',1)
add('duplicate',base,False,raw=raw)
raw = vectors[0]['raw']
add('integral exponent', base, raw=raw.replace('"bytes": 10', '"bytes": 10e0', 1))
add('fraction rounding', base, False, raw=raw.replace('"bytes": 10', '"bytes": 10.0000000000000001', 1))
add('unsafe exponent', base, False, raw=raw.replace('"bytes": 10', '"bytes": 1e999', 1))
open(Path(__file__).with_name('contract-vectors.json'),'w').write(json.dumps(vectors,ensure_ascii=False,indent=2)+'\n')
