local function count(...) return select("#", ...) end
local function first(...) local a = ... return a end
local function pack(...) return {...} end
local function pass(...) return ... end
print(count(1, nil, 3), first(9, 8), #pack(1, 2), pass(4, 5, 6))
print(count(), (pass(7, 8)))
