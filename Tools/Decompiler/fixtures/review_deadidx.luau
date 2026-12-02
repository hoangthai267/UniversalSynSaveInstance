local g = setmetatable({}, {__index = function(_, k) print("idx", k) return 1 end})
local unused = g.a
local _ = g.b
print("end")
