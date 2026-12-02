local count = 0
local function inc(n) count = count + n return count end
inc(2) inc(3)
print(count)
local function maker(base)
	return function(x) return base + x end
end
local add10 = maker(10)
print(add10(5), maker(1)(1))
local outer = 7
local function nest()
	return function() return outer * 2 end
end
print(nest()())
