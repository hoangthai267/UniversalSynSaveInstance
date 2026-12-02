local function f(a, b, c)
	local r1 = a and b
	local r2 = a or b
	local r3 = not a
	local r4 = (a and b) or c
	local r5 = a == nil
	local r6 = a ~= b
	print(r1, r2, r3, r4, r5, r6)
	if a and b then print("and") end
	if a or b then print("or") end
	if (a and b) or c then print("andor") end
	if not (a or b) then print("nor") end
	if a and not b then print("andnot") end
	print(b ~= nil and c ~= nil and b < c)
end
f(1, 2, 3) f(nil, 2, 3) f(false, false, nil) f(1, nil, 3) f(nil, nil, 3)
local function g(x, y)
	print(x < y, x <= y, x > y, x >= y, x == y, x ~= y)
	if x < y then print("lt") elseif x >= y + 1 then print("ge+1") end
end
g(1, 2) g(2, 2) g(3, 2)
