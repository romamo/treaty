### Fixed

- A declared exit whose context holds a value with no JSON form past the 10,000 values a context is converted in full, such as NaN, a dict with a non-str key, an object of an unregistered type, a value that holds itself, or nesting deeper than 400 levels, is refused with `INVALID_EXIT` again, as the same value within them is, rather than keeping its code with the value written as `...`. The part past the budget is still cut, and still checked visiting each container once (#705)
