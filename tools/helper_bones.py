"""Helper bones: Rust's hip AND ADS projection on one BO3 viewmodel (Ryan 2026-11-13 02:43 "Helper bones, test on
AK first"; hip-pose thread plan).

BO3 draws the viewmodel with one FOV per state and can't scale bones, so the rig is baked at Rust's HIP zoom
(projection_k_hip) and ADS gets the extra zoom as an exact depth scale about the eye, done with bones:
  * every skinned bone G gets a far bone G_f (child of G, same bind). A vertex at baked depth s (along the aim axis
    from the eye, reference pose) keeps its weights split (1-w) on G and w on G_f, w = (s - dmin) / (dmax - dmin).
  * in ADS each G_f moves (r - 1)(dmax - dmin) along the view axis and the whole rig (tag_torso) (r - 1) dmin, with
    r = k_ads / k_hip. A vertex then moves (r - 1)(dmin + w (dmax - dmin)) = (r - 1) s: depth x r about the eye,
    which is Rust's ADS zoom. At hip every offset is 0, so hip is Rust's hip zoom.
  * near clip (Rust's viewmodel camera near plane, which hides the SKS hand in ADS): triangles are split on the
    plane s = near in the reference pose, and the near side is weighted to near bones G_n (child of G, same bind)
    that ADS moves far out of view. Off until Rust's own near plane value is extracted ("near_clip": null)."""
from __future__ import annotations


def _depth(p, c, d):
    return sum((p[i] - c[i]) * d[i] for i in range(3))


def _lerp(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(len(a)))


def _mix_weights(wa, wb, t, cap=4):
    acc = {}
    for bi, w in wa:
        acc[bi] = acc.get(bi, 0.0) + w * (1 - t)
    for bi, w in wb:
        acc[bi] = acc.get(bi, 0.0) + w * t
    top = sorted(acc.items(), key=lambda x: -x[1])[:cap]
    s = sum(w for _, w in top) or 1.0
    return [(bi, w / s) for bi, w in top if w > 1e-6]


def _child_bone(model, bones, bind, gi, suffix, made):
    """bone G_<suffix>: child of G with G's bind pose, added to the view xmodel bones and the rig bone list."""
    if gi in made:
        return made[gi]
    src = model["bones"][gi]
    nb = dict(src, name=(src["name"] + suffix)[:63], parent=gi, index=len(model["bones"]))
    model["bones"].append(nb)
    if bones is not model["bones"]:
        bones.append(nb)
    if src["name"] in bind:
        bind[nb["name"]] = bind[src["name"]]
    made[gi] = nb["index"]
    return nb["index"]


def split_near(model, bones, bind, c, d, near):
    """Split triangles on the plane s = near (reference pose) and weight the near side to G_n bones."""
    verts = model["verts"]
    s = [_depth(v["offset"], c, d) for v in verts]
    near_bone = {}
    cut = {}  # (va, vb) edge -> (far copy, near copy)

    def new_vert(off, weights):
        verts.append({"index": len(verts), "offset": tuple(off), "weights": weights})
        s.append(near)
        return len(verts) - 1

    def edge_point(ca, cb):
        a, b = ca["vert"], cb["vert"]
        t = (near - s[a]) / (s[b] - s[a])
        key = (min(a, b), max(a, b))
        if key not in cut:
            ta = t if a < b else 1 - t
            lo, hi = verts[key[0]], verts[key[1]]
            off = _lerp(lo["offset"], hi["offset"], ta)
            w = _mix_weights(lo["weights"], hi["weights"], ta)
            cut[key] = (new_vert(off, w), new_vert(off, list(w)))
        n = _lerp(ca["normal"], cb["normal"], t)
        ln = sum(x * x for x in n) ** 0.5 or 1.0
        corner = dict(ca, normal=tuple(x / ln for x in n), color=tuple(int(round(x)) for x in _lerp(ca["color"], cb["color"], t)),
                      uv=[_lerp(ua, ub, t) for ua, ub in zip(ca["uv"], cb["uv"])])
        return dict(corner, vert=cut[key][0]), dict(corner, vert=cut[key][1])

    faces, n_split = [], 0
    near_verts = set()
    for f in model["faces"]:
        cs = f["corners"]
        side = [s[c_["vert"]] < near for c_ in cs]
        if all(side) or not any(side):
            if all(side):
                near_verts.update(c_["vert"] for c_ in cs)
            faces.append(f)
            continue
        n_split += 1
        far_poly, near_poly = [], []
        for i in range(3):
            a, b = cs[i], cs[(i + 1) % 3]
            (near_poly if side[i] else far_poly).append(a)
            if side[i] != side[(i + 1) % 3]:
                pf, pn = edge_point(a, b)
                far_poly.append(pf); near_poly.append(pn)
        for poly, is_near in ((far_poly, False), (near_poly, True)):
            for j in range(1, len(poly) - 1):
                faces.append(dict(f, corners=[poly[0], poly[j], poly[j + 1]]))
            if is_near:
                near_verts.update(p["vert"] for p in poly)
    model["faces"] = faces
    for vi in near_verts:
        v = verts[vi]
        v["weights"] = [(_child_bone(model, bones, bind, bi, "_n", near_bone), w) for bi, w in v["weights"]]
    return {"near_bones": near_bone, "near_verts": near_verts, "split": n_split}


def add(model, bones, bind, c, d, r, opts):
    """model: the baked view xmodel (bones == model["bones"] in rust_viewmodel). c: eye, d: aim axis (unit),
    r: k_ads / k_hip. Returns the info frame_parts and the ADS anims need."""
    info = {"dir": list(d), "r": r, "far": {}, "near": {}, "split": 0}
    near_verts = set()
    if opts.get("near_clip") is not None:
        nr = split_near(model, bones, bind, c, d, float(opts["near_clip"]))
        info["near"], near_verts, info["split"] = nr["near_bones"], nr["near_verts"], nr["split"]
    verts = model["verts"]
    s = [_depth(v["offset"], c, d) for v in verts]
    fv = [i for i in range(len(verts)) if i not in near_verts]
    if opts.get("mode") == "near":  # NEAR_ONLY: Rust's near clip alone (camera zoom does the ADS zoom)
        info.update(r=1.0, dmin=min(s[i] for i in fv), dmax=max(s[i] for i in fv), far_amount=0.0, torso=0.0,
                    max_weights=max(len(v["weights"]) for v in verts), near_from=float(opts.get("near_from", 0.5)),
                    c=list(c))
        return info
    dmin, dmax = min(s[i] for i in fv), max(s[i] for i in fv)
    span = (dmax - dmin) or 1.0
    mode = int(opts.get("weights", 8))
    mw = 0
    for i in fv:
        v = verts[i]
        w = (s[i] - dmin) / span
        ws = v["weights"]
        if mode >= 8:
            nw = [(bi, wt * (1 - w)) for bi, wt in ws] + \
                 [(_child_bone(model, bones, bind, bi, "_f", info["far"]), wt * w) for bi, wt in ws]
        else:  # 5: only the dominant influence is split; exact while w <= its weight
            top = max(ws, key=lambda t: t[1])
            fw = min(w, top[1])
            nw = [(bi, wt) for bi, wt in ws if (bi, wt) != top] + \
                 [(top[0], top[1] - fw), (_child_bone(model, bones, bind, top[0], "_f", info["far"]), fw)]
        nw = [(bi, wt) for bi, wt in nw if wt > 1e-6]
        t = sum(wt for _, wt in nw)
        v["weights"] = [(bi, wt / t) for bi, wt in nw]
        mw = max(mw, len(v["weights"]))
    info.update(dmin=dmin, dmax=dmax, far_amount=(r - 1.0) * span, torso=(r - 1.0) * dmin, max_weights=mw,
                near_from=float(opts.get("near_from", 0.5)), c=list(c))
    return info


def ads_plus(info, delta, mv3):
    """ADS delta (rd, tr) with the rig moved (r - 1) * (dmin + (c - a) . d) along the camera axis, a = the delta's
    eye (the iron sight eye c, or a sight/scope mod's own), so the depth scale is about the eye actually used."""
    rd, tr = delta
    rdt = [[rd[j][i] for j in range(3)] for i in range(3)]
    a = [-x for x in mv3(rdt, tr)]
    extra = (info["r"] - 1.0) * (info["dmin"] + sum((info["c"][i] - a[i]) * info["dir"][i] for i in range(3)))
    return rd, [tr[0] + extra, tr[1], tr[2]]


def pose_helpers(info, bones, poses, torso_delta, ads, mv3, hide):
    """Poses for the G_f / G_n bones of one frame: on G, plus the ADS fraction of the far offset / the hide."""
    dv = mv3(torso_delta[0], info["dir"]) if torso_delta is not None else info["dir"]
    amt = ads * info["far_amount"]
    for gi, fi in info["far"].items():
        p = poses.get(bones[gi]["name"])
        if p is not None:
            poses[bones[fi]["name"]] = (p[0], [p[1][i] + amt * dv[i] for i in range(3)])
    for gi, ni in info["near"].items():
        p = poses.get(bones[gi]["name"])
        if p is not None:
            h = hide if ads >= info["near_from"] else (0.0, 0.0, 0.0)
            poses[bones[ni]["name"]] = (p[0], [p[1][i] + h[i] for i in range(3)])


# ------------------------------------------------------------------ axis helpers ("mode": "axis")
# Rust squashes its viewmodel along the CAMERA view every frame; a squash baked into the mesh turns with each bone
# (SPAS deploy spins the gun 156 deg: the baked squash then stretches it along the wrong axis and it cuts through
# itself). Axis mode: 3 helper bones G_x, G_y, G_z per skinned bone; a vertex keeps (1 - U) on G and u_j / 3 on
# G_j, u_j = (x_j - lo_j) / span_j of its baked bind position, U = sum u_j / 3. Per frame G moves s = D(lo) and G_j
# moves s + 3 (D(lo + span_j e_j) - D(lo)), D = Rust's picture minus the baked rigid pose: an affine function of the
# bind position, so every vertex with 1-2 influences gets exactly D, Rust's view squash for that frame's camera
# (hip: about the camera along X by k_hip; ADS: about the eye along the aim axis by k_ads), at any bone rotation.
# 3-4 influence vertices (finger joints) take their dominant bone's helpers only.

def _mm(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _tr(a):
    return [[a[j][i] for j in range(3)] for i in range(3)]


def _mv(a, v):
    return [sum(a[i][k] * v[k] for k in range(3)) for i in range(3)]


def add_axis(model, bones, bind, c, d, k_hip, k_ads, opts):
    near, nsplit = {}, 0
    if opts.get("near_clip") is not None:  # near side on G_n bones first; they get their own axis helpers
        nr = split_near(model, bones, bind, c, d, float(opts["near_clip"]))
        near, nsplit = nr["near_bones"], nr["split"]
    verts = model["verts"]
    # BO3 caps a SKELETON (view bones + AP9 bones the anims convert against) at 255 bones: 3 helpers per bone while
    # they fit; the rest (leaf bones with the fewest vertices first: finger tips) get one rigid shift instead
    nvert = {}
    for v in verts:
        for bi, w in v["weights"]:
            nvert[bi] = nvert.get(bi, 0.0) + w
    budget = opts.get("bone_budget")
    helped = set(nvert)
    solo = {}
    if budget is not None:
        room = (int(budget) - len(model["bones"])) // 3
        if room < len(nvert):
            kids = {}
            for b in model["bones"]:
                kids.setdefault(b["parent"], []).append(b["index"])
            # leaves first (finger tips), then the smallest inner bones: those get the rigid shift at hip only
            leaves = sorted(nvert, key=lambda bi: (bool(kids.get(bi)), nvert[bi]))
            drop = leaves[:len(nvert) - max(room, 0)]
            helped -= set(drop)
            for bi in drop:
                pts = [v["offset"] for v in verts if any(b_ == bi for b_, _ in v["weights"])]
                solo[bi] = [sum(p_[j] for p_ in pts) / len(pts) for j in range(3)]
            inner = [bi for bi in drop if kids.get(bi)]
            if inner:
                print(f"   helper bones: {len(inner)} inner bones over the 255-bone skeleton budget (rigid shift at hip only)")
    lo = [min(v["offset"][j] for v in verts) for j in range(3)]
    hi = [max(v["offset"][j] for v in verts) for j in range(3)]
    span = [(hi[j] - lo[j]) or 1.0 for j in range(3)]
    made = [{}, {}, {}]
    axes = {}
    mw = 0
    for v in verts:
        u = [(v["offset"][j] - lo[j]) / span[j] / 3.0 for j in range(3)]
        U = sum(u)
        ws = v["weights"]
        cap = int(opts.get("weights", 8))
        hw = [t for t in ws if t[0] in helped]
        dom = [(max(hw, key=lambda t: t[1])[0], 1.0)] if hw else []
        if not hw:
            split, U = [], 0.0
        elif cap >= 8:
            split = ws if len(ws) <= 2 else dom
        elif cap <= 4 and len(ws) >= 2:
            # BO3 links 4 weights per vertex (the 16:12 build's linker logs: every 5-weight vertex was "Max bones
            # exceeded"): the top 2 bones + the dominant's X helper (view depth: the squash) and the larger of its
            # Y/Z helpers; the dropped axis's share stays on the bones (its offset is ~0: the squash is along X)
            ws = sorted(ws, key=lambda t: -t[1])[:2]
            t_ = sum(w for _, w in ws); ws = [(bi, w / t_) for bi, w in ws]
            split = dom
            u = list(u); u[1 if u[1] < u[2] else 2] = 0.0; U = sum(u)
        elif len(ws) <= 2:  # 2 bones + the dominant's helpers (5 weights: over BO3's 4, use "weights": 4)
            split = ws if len(ws) == 1 else dom
        elif opts.get("multi", "trunc") == "trunc":  # 3-4 bones: the top 2 + the dominant's helpers
            ws = sorted(ws, key=lambda t: -t[1])[:2]
            t_ = sum(w for _, w in ws); ws = [(bi, w / t_) for bi, w in ws]
            split = dom
        else:  # "none": keep the skin, no helpers (the bake's squash only)
            split, U = [], 0.0
        nw = [(bi, wt * (1 - U)) for bi, wt in ws]
        for bi, wt in split:
            hs = axes.setdefault(bi, [_child_bone(model, bones, bind, bi, "_" + "xyz"[j], made[j]) for j in range(3)])
            nw += [(hs[j], wt * u[j]) for j in range(3)]
        nw = [(bi, wt) for bi, wt in nw if wt > 1e-6]
        t = sum(wt for _, wt in nw)
        v["weights"] = [(bi, wt / t) for bi, wt in nw]
        mw = max(mw, len(v["weights"]))
    return {"mode": "axis", "c": list(c), "dir": list(d), "k_hip": k_hip, "k_ads": k_ads, "lo": lo, "span": span,
            "axes": axes, "solo": solo, "solo_inner": sorted(bi for bi in solo if any(b_["parent"] == bi for b_ in model["bones"])),
            "max_weights": mw, "far": {}, "near": near, "split": nsplit, "r": k_ads / k_hip,
            "near_from": float(opts.get("near_from", 0.5)),
            "dmin": 0.0, "dmax": 0.0, "far_amount": 0.0, "torso": 0.0}


def _unbake(info, x):
    """inverse of the hip bake (depth x k_hip about c along d)"""
    c, d, k = info["c"], info["dir"], info["k_hip"]
    s = sum((x[i] - c[i]) * d[i] for i in range(3))
    return [x[i] + (1.0 / k - 1.0) * s * d[i] for i in range(3)]


def _delta_fn(info, R, tb, Rb, bb, k, X, e):
    """D(x) for one bone: Rust's view-squashed point minus the baked rigid point, x = baked bind position.
    (R, tb): the bone's baked rig pose this frame, (Rb, bb): its baked bind; camera: squash k along X about e."""
    M = _mm(R, _tr(Rb))
    t, b = _unbake(info, tb), _unbake(info, bb)
    n = [t[i] - _mv(M, b)[i] for i in range(3)]
    mb = [tb[i] - _mv(M, bb)[i] for i in range(3)]

    def D(x):
        p = [a + n_ for a, n_ in zip(_mv(M, _unbake(info, x)), n)]
        s = sum((p[i] - e[i]) * X[i] for i in range(3))
        des = [p[i] + (k - 1.0) * s * X[i] for i in range(3)]
        cur = [a + m_ for a, m_ in zip(_mv(M, x), mb)]
        return [des[i] - cur[i] for i in range(3)]
    return D


def _offsets(info, D):
    lo, span = info["lo"], info["span"]
    s = D(lo)
    tj = []
    for j in range(3):
        x = list(lo); x[j] += span[j]
        q = D(x)
        tj.append([3.0 * (q[i] - s[i]) for i in range(3)])
    return s, tj


def camera_of(info, torso_delta):
    """camera axis X, eye e (unbaked rig space) and rotation for a torso delta (identity = hip camera)"""
    if torso_delta is None:
        return [1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    rt, tt = torso_delta
    rtt = _tr(rt)
    X = _mv(rtt, [1.0, 0.0, 0.0])
    e = _unbake(info, [-a for a in _mv(rtt, tt)])
    return X, e, rt


def pose_axis(info, bones, bind, poses, torso_delta, ads, tags=(), hide=(-1000.0, 0.0, 0.0)):  # behind the camera
    for gi, ni in info["near"].items():  # near bones: on G, or out of view once the ADS fraction passes near_from
        p = poses.get(bones[gi]["name"])
        if p is not None:
            h = hide if ads >= info["near_from"] else (0.0, 0.0, 0.0)
            poses[bones[ni]["name"]] = (p[0], [p[1][i] + h[i] for i in range(3)])
    X, e, rt = camera_of(info, torso_delta)
    rtt = _tr(rt)
    tt = torso_delta[1] if torso_delta is not None else [0.0, 0.0, 0.0]
    k = info["k_hip"] + ads * (info["k_ads"] - info["k_hip"])
    body_D = {}
    for gi, hs in info["axes"].items():
        g = bones[gi]["name"]
        if g not in poses or g not in bind:
            continue
        rw, tw = poses[g]
        R = _mm(rtt, rw)
        tb = _mv(rtt, [tw[i] - tt[i] for i in range(3)])
        D = _delta_fn(info, R, tb, bind[g][0], bind[g][1], k, X, e)
        body_D[g] = D
        s, tj = _offsets(info, D)
        ws = _mv(rt, s)
        poses[g] = (rw, [tw[i] + ws[i] for i in range(3)])
        for j in range(3):
            o = _mv(rt, tj[j])
            poses[bones[hs[j]]["name"]] = (rw, [tw[i] + ws[i] + o[i] for i in range(3)])
    for gi, cen in info.get("solo", {}).items():  # over the bone budget: one rigid shift, exact at the centroid
        g = bones[gi]["name"]
        if g not in poses or g not in bind:
            continue
        rw, tw = poses[g]
        R = _mm(rtt, rw)
        tb = _mv(rtt, [tw[i] - tt[i] for i in range(3)])
        D = _delta_fn(info, R, tb, bind[g][0], bind[g][1], k, X, e)
        body_D[g] = D
        ws = _mv(rt, D(cen))
        poses[g] = (rw, [tw[i] + ws[i] for i in range(3)])
    for tag, src in tags:  # muzzle flash / brass: the body bone's correction at the tag's bind point
        if tag in poses and src in body_D and tag in bind:
            q = _mv(rt, body_D[src](bind[tag][1]))
            poses[tag] = (poses[tag][0], [poses[tag][1][i] + q[i] for i in range(3)])


def axis_blend_parts(info, bones, sk, ads_delta, k, tw_rot):
    """2-part ADS transition: helper poses (skeleton bind + offset, the linker's parent for bones not in the
    anim) and the tag_torso extra, at ADS fraction k. Exact at the reference pose (bones at bind)."""
    Xh, eh, _ = camera_of(info, None)
    Xa, ea, ra = camera_of(info, ads_delta)
    out = []
    sh = sa = None
    for gi, hs in info["axes"].items():
        g = bones[gi]["name"]
        Rb, bb = sk[g] if g in sk else (None, None)
        if Rb is None:
            continue
        # rig-space bind (the delta functions want rig space): skeleton = tag_weapon pose * rig
        Dh = _delta_fn(info, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0], info["k_hip"], Xh, eh)
        Da = _delta_fn(info, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0], info["k_ads"], Xa, ea)
        sh, th = _offsets(info, Dh)
        sa, ta = _offsets(info, Da)
        hid = gi in set(info["near"].values()) and k >= info["near_from"]
        back = _mv(tw_rot, [-1000.0 * x for x in info["dir"]])  # behind the ADS camera (rig aim axis -> view axis)
        for j in range(3):
            o = [(1 - k) * th[j][i] + k * ta[j][i] for i in range(3)]
            o = _mv(tw_rot, o)
            if hid:  # a near bone's helpers go out of view with it
                o = [o[i] + back[i] for i in range(3)]
            out.append((bones[hs[j]]["name"], (Rb, [bb[i] + o[i] for i in range(3)])))
    for gi, ni in info["near"].items():
        n_ = bones[ni]["name"]
        if ni in info.get("solo", {}):  # written (hidden) by the solo loop below: one part per bone
            continue
        if n_ in sk:
            h = _mv(tw_rot, [-1000.0 * x for x in info["dir"]]) if k >= info["near_from"] else (0.0, 0.0, 0.0)
            out.append((n_, (sk[n_][0], [sk[n_][1][i] + h[i] for i in range(3)])))
    I3, Z3 = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0.0, 0.0, 0.0]
    Dh = _delta_fn(info, I3, Z3, I3, Z3, info["k_hip"], Xh, eh)
    Da = _delta_fn(info, I3, Z3, I3, Z3, info["k_ads"], Xa, ea)
    sh0, sa0 = Dh(info["lo"]), Da(info["lo"])
    for gi, cen in info.get("solo", {}).items():  # leaf bone: its ADS linear part, frozen on its parent in ADS
        g = bones[gi]["name"]
        if g not in sk or gi in info.get("solo_inner", ()):  # inner bone: writing it would drag its children
            continue
        Rb, bb = sk[g]
        par = bones[gi]["parent"]
        ps = sh0 if par in info["axes"] else Z3
        dh, da = Dh(cen), Da(cen)
        lin = [(da[i] - sa0[i]) - (dh[i] - sh0[i]) for i in range(3)]
        o = _mv(tw_rot, [dh[i] - ps[i] + k * lin[i] for i in range(3)])
        if gi in set(info["near"].values()) and k >= info["near_from"]:  # a near bone: out of view in ADS
            back = _mv(tw_rot, [-1000.0 * x for x in info["dir"]])
            o = [o[i] + back[i] for i in range(3)]
        out.append((g, (Rb, [bb[i] + o[i] for i in range(3)])))
    extra = [0.0, 0.0, 0.0]
    if sh is not None:
        extra = _mv(ra, [sa[i] - sh[i] for i in range(3)])
    return out, extra


def ap9_keep(ap9, keep):
    """BO3 skeleton budget: of AP9's bones keep the tags and the arm roots (J_ bones whose parent isn't J_, plus
    every ancestor of a kept bone). The BO3 arms are hidden from the shoulders; their other bones follow."""
    bs = ap9["bones"]
    is_j = lambda i: bs[i]["name"].upper().startswith("J_")
    need = {i for i in keep if not is_j(i) or bs[i]["parent"] < 0 or not is_j(bs[i]["parent"])}
    for i in list(need):
        p = bs[i]["parent"]
        while p >= 0 and p not in need:
            need.add(p); p = bs[p]["parent"]
    return [i for i in keep if i in need]


def ap9_skeleton_keep(ap9, prune=True):
    """the AP9 bones rust_viewmodel's skeleton keeps: tag_weapon and everything not under it (its gun tags go),
    pruned to tags + arm roots for the bone budget"""
    bs = ap9["bones"]
    tw = [b["name"] for b in bs].index("tag_weapon")

    def under_weapon(i):
        while i >= 0:
            if i == tw:
                return True
            i = bs[i]["parent"]
        return False
    keep = [i for i in range(len(bs)) if i == tw or not under_weapon(i)]
    return ap9_keep(ap9, keep) if prune else keep
