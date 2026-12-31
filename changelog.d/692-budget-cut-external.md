### Fixed

- A declared exit whose context holds a `treaty.External` past the 10,000 values a context is converted in full is refused with `INVALID_EXIT` again, as one within them is, rather than keeping its code with the External written as `...`. The part past the budget is still cut; it is checked for an External visiting each container once, so a context of containers shared many times over is still written at once (#692)
