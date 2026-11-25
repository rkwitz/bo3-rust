"""tools/extract_rust_fx.py: inspect Rust's explosion effect prefabs (rocket + 40mm HE): resolve the explosionEffect guids through the
GameManifest, walk the prefab hierarchy, and dump every ParticleSystem (main module, emission, shape, size/colour over
lifetime, texture sheet) with its renderer's material and textures (name, size, pathid)."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import UnityPy, doctor, extract_rust as E
GUIDS = {'rocket': 'da9302d6a741cf745bdcc807d2660c78', 'mgl_40mm_he': '94d47fb8f28ea1444b2d85cc0e99cdbb'}
rust = E.find_rust(doctor.load_env()); shared = rust / 'Bundles' / 'shared'
sc = E._unity_files(UnityPy.load(str(shared / 'assetscenes.bundle')))
cf = E._unity_files(UnityPy.load(str(shared / 'content.bundle')))
tex = {}
for i in range(5):
    tex.update(E._unity_files(UnityPy.load(str(shared / f'textures.{i}.bundle'))))
cont = {}
for f in cf.values():
    for o in f.objects.values():
        if o.type.name == 'AssetBundle':
            for k, v in o.read_typetree()['m_Container']:
                cont[v['asset']['m_PathID']] = k
man_id = next(pid for pid, p in cont.items() if p == 'assets/manifest.asset')
man = next(f.objects[man_id] for f in cf.values() if man_id in f.objects)
g2p = {p['guid']: p['name'].lower() for p in man.read_typetree().get('prefabProperties', [])}
allf = {**cf, **sc, **tex}
def resolve(p, f):
    if not isinstance(p, dict) or not p.get('m_PathID'):
        return None, None
    if p.get('m_FileID', 0) == 0:
        return f.objects.get(p['m_PathID']), f
    if p['m_FileID'] - 1 >= len(f.externals):
        return None, None
    ext = f.externals[p['m_FileID'] - 1].path.replace('\\', '/').split('/')[-1].lower()
    tf = allf.get(ext)
    return (tf.objects.get(p['m_PathID']) if tf else None), tf
def curve(c):
    if not isinstance(c, dict): return c
    out = {'mode': c.get('minMaxState'), 'scalar': c.get('scalar')}
    mc = (c.get('maxCurve') or {}).get('m_Curve')
    if mc: out['curve'] = [(round(k['time'], 3), round(k['value'], 3)) for k in mc]
    if c.get('minScalar') is not None: out['min'] = c.get('minScalar')
    return out
result = {}
for key, guid in GUIDS.items():
    path = g2p.get(guid)
    print(key, guid, '->', path, flush=True)
    name = path
    root = None
    for sf in sc.values():
        for o in sf.objects.values():
            if o.type.name == 'GameObject' and (E._unity_name(o) or '').lower() == name:
                root = (o, sf); break
        if root: break
    if not root:
        print('  root not found'); continue
    systems = []
    stack = [(root[0], root[1], name)]
    while stack:
        go_o, f, gpath = stack.pop()
        go = go_o.read_typetree()
        comps = {}
        for c in go.get('m_Component', []):
            co, cfile = resolve(c['component'], f)
            if co is None: continue
            comps[co.type.name] = (co, cfile)
            if co.type.name == 'Transform':
                d = co.read_typetree()
                for ch in d.get('m_Children', []):
                    t, tfile = resolve(ch, cfile)
                    if t is None: continue
                    g, gf = resolve(t.read_typetree()['m_GameObject'], tfile)
                    if g is not None: stack.append((g, gf, gpath + '/' + (E._unity_name(g) or '')))
        if 'ParticleSystem' in comps:
            ps = comps['ParticleSystem'][0].read_typetree()
            m = ps.get('InitialModule', {})
            info = {'path': gpath, 'duration': ps.get('lengthInSec'), 'looping': ps.get('looping'),
                    'lifetime': curve(m.get('startLifetime')), 'speed': curve(m.get('startSpeed')),
                    'size': curve(m.get('startSize')), 'maxParticles': m.get('maxNumParticles'),
                    'gravity': curve(m.get('gravityModifier')),
                    'bursts': [(b.get('time'), curve(b.get('countCurve'))) for b in (ps.get('EmissionModule') or {}).get('m_Bursts', [])],
                    'rate': curve((ps.get('EmissionModule') or {}).get('rateOverTime')),
                    'shape': {k: (ps.get('ShapeModule') or {}).get(k) for k in ('type', 'radius', 'angle')},
                    'sizeOverLife': curve(((ps.get('SizeModule') or {}).get('curve'))) if (ps.get('SizeModule') or {}).get('enabled') else None,
                    'sheet': {k: (ps.get('UVModule') or {}).get(k) for k in ('enabled', 'tilesX', 'tilesY')}}
            if 'ParticleSystemRenderer' in comps:
                r, rf = comps['ParticleSystemRenderer']
                rd = r.read_typetree()
                info['render_mode'] = rd.get('m_RenderMode')
                mats = []
                for mp in rd.get('m_Materials', []):
                    mo, mf = resolve(mp, rf)
                    if mo is None: continue
                    md = mo.read_typetree(); tx = []
                    for t in md.get('m_SavedProperties', {}).get('m_TexEnvs', []):
                        if isinstance(t, (list, tuple)): t = {'Key': t[0], 'Value': t[1]}
                        to, tf = resolve(t['Value']['m_Texture'], mf)
                        if to is not None:
                            td = to.read_typetree()
                            tx.append({'slot': t['Key'], 'name': td.get('m_Name'), 'w': td.get('m_Width'), 'h': td.get('m_Height'), 'pathid': to.path_id})
                    cols = {(c[0] if isinstance(c, (list, tuple)) else c['Key']): (c[1] if isinstance(c, (list, tuple)) else c['Value']) for c in md.get('m_SavedProperties', {}).get('m_Colors', [])}
                    mats.append({'name': md.get('m_Name'), 'textures': tx, 'colors': {k: v for k, v in cols.items() if 'Color' in k or 'Tint' in k}})
                info['materials'] = mats
                if rd.get('m_Mesh', {}).get('m_PathID'):
                    mo, _ = resolve(rd['m_Mesh'], rf)
                    info['mesh'] = mo.read_typetree().get('m_Name') if mo is not None else None
            systems.append(info)
    result[key] = {'prefab': path, 'systems': systems}
    print(f'  {len(systems)} particle systems', flush=True)
out = Path(__file__).resolve().parents[1] / 'reference' / 'rust' / '_fx' / 'explosions.json'
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(result, indent=1, default=str))
print('->', out)
