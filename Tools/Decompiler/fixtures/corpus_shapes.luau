-- shapes found in the corpus run
local function sq(t) local u = 1 - t return 1 - u * u end
print(sq(0.5), sq(2))
local function clampsq(a) local c = math.clamp(a, 0, 1) return c * c end
print(clampsq(3), clampsq(0.5))
local Flags = { env = "prod", open = { v = true } }
function Flags.open:Get() return self.v end
local function enabled(env)
	return env == "dev" or env == "test" or (env == "prod" and Flags.open:Get() == true)
end
print(enabled("dev"), enabled("test"), enabled("prod"), enabled("x"))
local function same(a, b, k, x, y)
	if a then
		local old = a[k]
		a[k] = b
		if x then return old == b end
	end
	return not (y and y[k] == x)
end
print(same({1}, 1, 1, true), same(nil, 1, 1, nil, {5}), same(nil, 1, 1, 5, {5}))
local A, B = {}, {}
local function pickset(flag)
	local j
	if flag then j = A else j = B end
	j.x = 1
	j.y = flag
end
pickset(true) pickset(false)
print(A.x, A.y, B.x, B.y)
local function maybe(t, k) for _, v in ipairs(t[k] or {}) do print("m", v) end end
maybe({a = {1, 2}}, "a") maybe({}, "b")
