local function add(a, b) return a + b end
local function multi() return 1, 2, 3 end
print(add(1, 2))
print(multi())
print((multi()))
local x, y, z = multi()
print(x, y, z)
local s = string.format("%d-%s", 5, "q")
print(s, math.max(3, 9, 4), #s)
local obj = { n = 2 }
function obj.get(self, k) return self.n * k end
print(obj:get(10), obj.get(obj, 3))
print(select(2, multi()))
local t = {}
t.a = add(4, 5)
print(t.a, string.rep("ab", 3))
