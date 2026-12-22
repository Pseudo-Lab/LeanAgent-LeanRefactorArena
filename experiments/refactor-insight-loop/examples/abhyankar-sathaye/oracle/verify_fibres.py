#!/usr/bin/env python3
"""Independent computational checks for the note
   "An integral Abhyankar–Sathaye counterexample: grading, fibres, and a Kaliman-type statement".

No Lean, no project code is imported: every formula is re-typed from the note.
Exit code 0 iff every check passes.  Requires: python3 (>=3.8), sympy.

Checks
  [I1]-[I8]  exact polynomial identities over Z (sympy)                     -> Sections 1-4 of the note
  [E1]-[E3]  explicit isomorphism psi/phi of Theorem 4.1, evaluated at random
             points over the prime field F_q, q = 2^61-1 (Schwartz–Zippel)  -> Theorem 4.1
  [E4]       full enumeration of F_p^4 for p in {2,3,5,7,11,13}: every fibre
             F=c with 1+c != 0 has exactly p^3 points and phi, psi are inverse
             bijections between it and F_p^3                                -> Theorem 4.1, Remark 4.4
"""
import json, random, sys, time
import sympy as sp

FAIL = []
def check(name, ok, detail=""):
    ok = bool(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  -- {detail}" if detail else ""))
    # machine-readable line for the lrl oracle protocol: {"id", "pass", "detail"}
    print(json.dumps({"id": name.split()[0], "pass": ok, "detail": name}, ensure_ascii=False))
    if not ok:
        FAIL.append(name)

# ---------------------------------------------------------------- definitions (note, §1)
def S_(h, u, v, w): return 2*u**3*v + 3*u**4*w + h*(v**2 - 3*u**2*w**2) + h**2*w**3
def P_(x, y, s):    return -2*s**2*x + 3*s*y**2 - 3*s**3*y
def Al(x, s, lam):     return lam + 2*s**2*x + 4*s**5                       # alpha_lambda
def Be(x, y, s, lam):  return (3*s**3 - 3*s*y)*(lam + 2*s**2*x) - 4*s**4*y**2  # beta_lambda

h, u, v, w, X, Y, T, lam, mu, t = sp.symbols('h u v w X Y T lam mu t')
xs, ys, ss = sp.symbols('x y s')
x = u**3 + h*v
y = -u**2 + h*w
S = sp.expand(S_(h, u, v, w))
F = sp.expand(h - P_(x, y, S) - 1)
SX, SY = x + S**3, y - S**2

# ---------------------------------------------------------------- Section 1: identities
check("I1 cusp: x^2+y^3 = h*S", sp.expand(x**2 + y**3 - h*S) == 0)
check("I2 shift: (x+s^3)^2+(y-s^2)^3 = x^2+y^3 - s*P(x,y,s)",
      sp.expand((xs + ss**3)**2 + (ys - ss**2)**3 - (xs**2 + ys**3 - ss*P_(xs, ys, ss))) == 0)
check("I3 ambient: X^2+Y^3 = S*(1+F) in Z[h,u,v,w]", sp.expand(SX**2 + SY**3 - S*(1 + F)) == 0)
pF = sp.Poly(F, h, u, v, w)
check("I0 F has integer coefficients", all(c.is_integer for c in pF.coeffs()),
      f"{len(pF.terms())} terms, total degree {pF.total_degree()}")

# ---------------------------------------------------------------- Section 2: integral critical point
grad = [sp.diff(F, z) for z in (h, u, v, w)]
pt = {h: 2, u: -1, v: 0, w: 1}
vals = {k: sp.simplify(e.subs(pt)) for k, e in dict(x=x, y=y, S=S, X=SX, Y=SY, F=F).items()}
check("I4 p'=(2,-1,0,1): x=-1,y=1,S=1,X=Y=0,F=-1",
      vals == dict(x=-1, y=1, S=1, X=0, Y=0, F=-1), str(vals))
check("I4 grad F(p') = 0 over Z", [g.subs(pt) for g in grad] == [0, 0, 0, 0])
J = sp.Matrix([[sp.diff(f, z) for z in (h, u, v, w)] for f in (SX, SY)]).subs(pt)
check("I4' rank d(X,Y)(p') = 2 (so {X=Y=0} is smooth of dim 2 at p')", J.rank() == 2, str(J.tolist()))

# ---------------------------------------------------------------- Section 3: grading
sub = {h: mu**5*h, u: mu*u, v: v/mu**2, w: w/mu**3}
for name, e, d in (("x", x, 3), ("y", y, 2), ("S", S, 1), ("F+1", F + 1, 5)):
    check(f"I5 weight({name}) = {d} for weights (h,u,v,w)=(5,1,-2,-3)",
          sp.simplify(e.subs(sub, simultaneous=True) - mu**d*e) == 0)
euler = 5*h*grad[0] + u*grad[1] - 2*v*grad[2] - 3*w*grad[3]
check("I6 Euler: 5h F_h + u F_u - 2v F_v - 3w F_w = 5(F+1)", sp.expand(euler - 5*(F + 1)) == 0)
D = lambda f: h*sp.diff(f, u) - 3*u**2*sp.diff(f, v) + 2*u*sp.diff(f, w)   # preprint's derivation
check("I9 D = h d/du - 3u^2 d/dv + 2u d/dw kills h, x, y, S (preprint, Introduction)",
      all(sp.expand(D(f)) == 0 for f in (h, x, y, S)))
wts = {h: 5, u: 1, v: -2, w: -3}
check("I9' D is homogeneous of weight 4 (h d/du: 5-1, u^2 d/dv: 2+2, u d/dw: 1+3)",
      {wts[h] - wts[u], 2*wts[u] - wts[v], wts[u] - wts[w]} == {4})
fam = {h: 2*t**5, u: -t, v: 0, w: t**-3}
check("I6' orbit (2t^5,-t,0,t^-3): F=-1, grad F=0",
      sp.simplify(F.subs(fam)) == -1 and all(sp.simplify(g.subs(fam)) == 0 for g in grad))

# ---------------------------------------------------------------- Section 4: fibres
lhs = Al(xs, ss, lam)*h + Be(xs, ys, ss, lam)*ys - lam**2
rhs = (lam + 2*ss**2*xs)*(h - lam - P_(xs, ys, ss)) - 4*ss**4*(xs**2 + ys**3 - ss*h)
check("I7 homogenized Bezout: a_l h + b_l y - l^2 = (l+2s^2x)(h-l-P) - 4s^4(x^2+y^3-sh)",
      sp.expand(lhs - rhs) == 0)
check("I7' at lambda=1 it is the Lean certificate (Identities.bezout_certificate)",
      sp.expand((lhs - rhs).subs(lam, 1)) == 0 and Al(xs, ss, 1) == 1 + 2*ss**2*xs + 4*ss**5)
# weighted homogeneity of the homogenized certificate when deg(lambda) = 5 (spec v2.1, finding 2)
wsub = {lam: mu**5*lam, h: mu**5*h, xs: mu**3*xs, ys: mu**2*ys, ss: mu*ss}
check("I10 with deg(h,x,y,s,lam)=(5,3,2,1,5): a_l*h, b_l*y, lam^2 are homogeneous of degree 10",
      all(sp.expand(e.subs(wsub, simultaneous=True) - mu**10*e) == 0
          for e in (Al(xs, ss, lam)*h, Be(xs, ys, ss, lam)*ys, lam**2)))
sP = (X**2 + Y**3)/lam
xP, yP = X - sP**3, Y + sP**2
hP = lam + P_(xP, yP, sP)
check("I8 plane_lambda: with s=(X^2+Y^3)/l, x=X-s^3, y=Y+s^2, h=l+P: x^2+y^3 = h s",
      sp.simplify(sp.expand(xP**2 + yP**3 - hP*sP)) == 0)

# ---------------------------------------------------------------- explicit isomorphism, mod M
def psi(Xv, Yv, Tv, l, M):
    """K[h,u,v,w]/(F-c) -> K[X,Y,T], c = l-1 (Theorem 4.1): returns (h,u,v,w) and B-values."""
    li = pow(l, -1, M)
    s_ = li*(Xv**2 + Yv**3) % M
    x_ = (Xv - s_**3) % M
    y_ = (Yv + s_**2) % M
    h_ = (l + P_(x_, y_, s_)) % M
    a = li*li*Al(x_, s_, l) % M
    b = li*li*Be(x_, y_, s_, l) % M
    U = (h_*Tv - b*x_) % M
    G = (y_*Tv + a*x_) % M
    W = (a*(1 + b*y_)*(y_ + U**2) + b**2*(s_ - h_*G**2 + 2*U*y_*G)) % M
    V = (G - U*W) % M
    return (h_, U, V, W), (x_, y_, s_, a, b)

def phi(hv, uv, vv, wv, l, M):
    """K[X,Y,T] -> K[h,u,v,w]/(F-c): X -> x+S^3, Y -> y-S^2, T -> a u + b (v + u w)."""
    li = pow(l, -1, M)
    x_ = (uv**3 + hv*vv) % M
    y_ = (-uv**2 + hv*wv) % M
    s_ = S_(hv, uv, vv, wv) % M
    a = li*li*Al(x_, s_, l) % M
    b = li*li*Be(x_, y_, s_, l) % M
    return ((x_ + s_**3) % M, (y_ - s_**2) % M, (a*uv + b*(vv + uv*wv)) % M)

def Fval(hv, uv, vv, wv, M):
    x_ = uv**3 + hv*vv; y_ = -uv**2 + hv*wv; s_ = S_(hv, uv, vv, wv)
    return (hv - P_(x_ % M, y_ % M, s_ % M) - 1) % M

# [E1-E3] Schwartz–Zippel over F_q, lambda random (so lambda is generic, not a 5th power in general)
q = 2**61 - 1
rng = random.Random(20261220)
ok1 = ok2 = ok3 = True
for _ in range(200):
    l = rng.randrange(1, q); Xv, Yv, Tv = (rng.randrange(q) for _ in range(3))
    (hv, uv, vv, wv), (x_, y_, s_, a, b) = psi(Xv, Yv, Tv, l, q)
    ok1 &= (a*hv + b*y_) % q == 1
    ok2 &= Fval(hv, uv, vv, wv, q) == (l - 1) % q
    ok3 &= phi(hv, uv, vv, wv, l, q) == (Xv, Yv, Tv)
check("E1 in B_lambda: a h + b y = 1 at psi-values (200 random points, F_q)", ok1)
check("E2 F(psi(X,Y,T)) = lambda - 1 identically (200 random points incl. random lambda)", ok2)
check("E3 phi(psi(X,Y,T)) = (X,Y,T) identically (200 random points)", ok3)

# [E4] exhaustive over small primes, including characteristics 2, 3, 5
t0 = time.time()
summary = []
for p in (2, 3, 5, 7, 11, 13):
    fib = {}
    for hv in range(p):
        for uv in range(p):
            for vv in range(p):
                for wv in range(p):
                    fib.setdefault(Fval(hv, uv, vv, wv, p), []).append((hv, uv, vv, wv))
    good = True
    for c in range(p):
        l = (1 + c) % p
        pts = fib.get(c, [])
        if l == 0:
            summary.append(f"p={p}: #F^-1(-1) = {len(pts)}")
            continue
        good &= len(pts) == p**3
        good &= all(psi(*phi(*P4, l, p), l, p)[0] == P4 for P4 in pts)      # psi o phi = id on fibre
        good &= all(Fval(*psi(a_, b_, c_, l, p)[0], p) == c and              # psi lands in fibre
                    phi(*psi(a_, b_, c_, l, p)[0], l, p) == (a_, b_, c_)      # phi o psi = id on F_p^3
                    for a_ in range(p) for b_ in range(p) for c_ in range(p))
    check(f"E4p{p} every fibre F=c with 1+c!=0 has p^3 points; phi, psi inverse bijections", good)
print("     data (not a claim):", "; ".join(summary), f"[{time.time()-t0:.1f}s]")

print("\nALL CHECKS PASSED" if not FAIL else f"\nFAILED: {FAIL}")
sys.exit(1 if FAIL else 0)
