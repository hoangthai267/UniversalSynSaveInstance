local sum = 0
for i = 1, 10 do sum = sum + i end
for i = 10, 1, -3 do sum = sum + i end
for _ = 1, 3 do sum = sum * 2 end
print(sum)
local t = {5, 6, 7, x = 1}
local keys = 0
for k, v in pairs(t) do keys = keys + 1 end
for i, v in ipairs(t) do print(i, v) end
for k in next, {a = 1} do print(k) end
local function iter(n)
	local i = 0
	return function()
		i = i + 1
		if i <= n then return i end
	end
end
for v in iter(3) do print("it", v) end
local n = 0
while n < 5 do n = n + 1 end
print(n, keys)
repeat
	local m = n * 2
	n = n - 1
until m < 4
print(n)
for i = 1, 10 do
	if i % 2 == 0 then
		if i > 6 then break end
		continue
	end
	print("odd", i)
end
local x = 0
while true do
	x = x + 1
	if x > 3 then break end
end
print(x)
for i = 1, 3 do
	for j = 1, 3 do
		local k = 0
		while k < j do k = k + 1 end
		if j == i then print(i, j, k) end
	end
end
local fns = {}
for i = 1, 3 do fns[i] = function() return i * 10 end end
print(fns[1](), fns[3]())
