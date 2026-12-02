local t = {}
t.a = 1
t.b = t.a
print(t.b)
local s = {}
s[1] = 1
s.f = function() return s end
print(s.f() == s)
local r = {x = 1}
r.y = #r
r.z = rawget(r, "x")
print(r.y, r.z)
local q = {}
q.n = q
print(q.n == q)
