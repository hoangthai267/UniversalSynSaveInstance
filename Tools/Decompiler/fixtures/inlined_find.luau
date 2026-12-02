-- at -O2 `find` is inlined: its early return becomes a break that skips the "not found" code after the loop
local function find(list, want)
	for _, x in list do
		if x.id == want then return x end
	end
	return nil
end
local function show(list, want)
	local found = find(list, want)
	for _, x in list do x.visible = x == found end
	return found
end
local items = { { id = 1 }, { id = 2 } }
print(show(items, 2) == items[2], items[1].visible, items[2].visible, show(items, 9))
local function firstOdd(n)
	local r
	for i = 1, n do
		if i % 2 == 1 and i > 2 then r = i break end
	end
	return r
end
print(firstOdd(10), firstOdd(2))
