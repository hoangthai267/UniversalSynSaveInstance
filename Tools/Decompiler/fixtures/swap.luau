local a, b, c = 1, 2, 3
a, b = b, a
print(a, b)
a, b, c = c, a, b
print(a, b, c)
local t = {1, 2}
t[1], t[2] = t[2], t[1]
print(t[1], t[2])
