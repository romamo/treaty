# Decisions

Rules the maintainers settled, numbered in order. Triage designs and code reviews check
every change against the entries whose "Applies to" it touches. Change a rule by adding an
entry that supersedes it, never by editing an old one.

## D-1: --format is the representation flag

- Decided: 2026-09-25, in romamo/treaty#317
- Rule: Output representation is chosen with --format (and TREATY_FORMAT); no global --output or alias selects it, since --output PATH names the file a command writes its data to
- Why: --output usually names a destination, and reserving it globally for representation would take that name from every command built on treaty, even though the CLI Agent Spec's checks use --output json
- Applies to: src/treaty/_app.py, src/treaty/_flags.py, global options, CLI flags
- Enforced by: review

## D-2: Broad catches only where user code runs

- Decided: 2026-09-25, in romamo/treaty#317
- Rule: except Exception or BaseException appears only around user code (the handler, __post_init__, a scalar's parse= or serialize=, renderers, hooks) or to re-raise on another thread, each marked '# noqa: BLE001 - <reason>'; a handler crash becomes a HANDLER_CRASHED envelope with exit 1, and framework failures raise specific types
- Why: The README promises a response envelope on every exit, so a handler bug can't crash the process; everywhere else the project fails fast
- Applies to: src/treaty/*.py, error handling
- Enforced by: review (ruff's BLE rules aren't enabled)

## D-3: Python 3.14 is the floor

- Decided: 2026-10-01, in romamo/treaty#103
- Rule: requires-python stays >=3.14; a library that supports older Pythons ships its treaty CLI as an optional extra, as the docs from #114 describe
- Why: Lowering the floor to 3.12 was asked for and refused; the documented extra covers libraries with older floors
- Applies to: pyproject.toml, Python versions
- Enforced by: review

## D-4: Pull requests run CI on Ubuntu only

- Decided: 2026-10-01, in romamo/treaty#167
- Rule: A pull request runs lint, tests, and the scaffold on Ubuntu only; macOS, Windows, and free-threaded 3.14t run on main, on release commits, and on a PR labelled full-ci, which a PR touching fd-1 interception, signals, file locking, paths, or Windows retries carries
- Why: Serial landing re-runs PR CI on every rebase, and macOS was the long pole; the release bot's full matrix still gates every release
- Applies to: .github/workflows/*, CI
- Enforced by: .github/workflows/ci.yml
- Superseded by: D-22

## D-5: Output unions must be tagged

- Decided: 2026-10-04, in romamo/treaty#328
- Rule: A union of output types, anywhere in a command's output (the return type, list items, dict values, or fields), is accepted only when every member can be told apart, by a Literal tag field or by required keys no other member has; it is published as oneOf, and an untagged union is refused at registration with a message on adding a tag
- Why: An agent reading a response must know which shape it got without trying each schema; X | None keeps its anyOf with null
- Applies to: src/treaty/_types.py, src/treaty/_schema.py, src/treaty/_out.py, output types
- Enforced by: review
- Superseded by: D-7

## D-6: ordered=True covers every array in a command's output

- Decided: 2026-10-04, in romamo/treaty#329
- Rule: ordered=True on a command keeps handler order for every array in its output whatever the return type, except an array whose field declares its own sort (Out(sort_key=) or x-sort-key), which the more specific declaration sorts; per-property x-ordered is the finer-grained route, and there is no adapter-level ordering option
- Why: A typed return must not be less expressive than a dict return, and one command-level switch avoids a second API for the same thing
- Applies to: src/treaty/_out.py, src/treaty/_app.py, ordered, output arrays
- Enforced by: review
- Superseded by: D-11

## D-7: Output unions must be tagged, by a Literal or an enum

- Decided: 2026-10-04, in romamo/treaty#342
- Rule: A union of output types, anywhere in a command's output (the return type, list items, dict values, or fields), is accepted only when every member can be told apart, by a Literal or enum tag field every member requires with no shared value, or by required keys no other member has; it is published as oneOf, and an untagged union is refused at registration with a message on adding a tag
- Why: An agent reading a response must know which shape it got without trying each schema; an enum is a closed set of values like a Literal, and pydantic models often tag with one
- Applies to: src/treaty/_types.py, src/treaty/_schema.py, src/treaty/_out.py, src/treaty/_protect.py, output types
- Enforced by: review
- Supersedes: D-5

## D-8: A renderer's context comes by arity

- Decided: 2026-10-06, in romamo/treaty#357
- Rule: A renderer that takes two parameters is called render(data, RenderContext); one that takes one is called render(data); renderers never receive Ctx
- Why: Existing one-parameter renderers keep working, and a renderer sees only what rendering needs (color, width), not the handler's context
- Applies to: src/treaty/_command.py, src/treaty/_app.py, renderers, FormatRenderer
- Enforced by: review

## D-9: Cleanup cut short by the grace is a warning in the envelope

- Decided: 2026-10-06, in romamo/treaty#379
- Rule: When an async handler or async stream source is still running after its cancellation grace, the run reports it as a CLEANUP_FAILED warning in the envelope (and error.context.cleanup_failed on the error), not only as a stderr note
- Why: An agent reads the JSON envelope, not stderr; it has to learn that cleanup (a connection, a lock, a flush) may not have finished
- Applies to: src/treaty/_aio.py, src/treaty/_app.py, cancellation, timeouts, async handlers
- Enforced by: review

## D-10: Streams on stdout use the spec's line shape

- Decided: 2026-10-07, in romamo/treaty#389
- Rule: A stream on stdout writes bare item lines (_seq when numbered), then exactly one terminal line: a "_summary": true line with the ResponseMeta fields, or an error envelope on failure; cancellation ends CANCELLED with data {"partial": true} and error.context.signal; exec lines and App.call keep one envelope per event
- Why: REQ-O-004 and REQ-F-069 define stream lines this way, and a spec-reading agent stopped at treaty's first envelope line; changing the wire format after 1.0 would need a major version
- Applies to: src/treaty/_app.py, streams, jsonl, stdin_records
- Enforced by: review; the spec kit's stream_contract and stream_sigint checks

## D-11: ordered=True leaves set arrays sorted

- Decided: 2026-10-07, in romamo/treaty#387
- Rule: ordered=True keeps handler order for every array in a command's output except one whose field declares its own sort (Out(sort_key=) or x-sort-key) or one with uniqueItems: true (a set or frozenset), which keeps its canonical sort and gets no x-ordered; an explicit per-property x-ordered: true on a set still wins
- Why: A set has no order of its own, so following handler order made output follow the hash seed
- Applies to: src/treaty/_out.py, src/treaty/_app.py, ordered, output arrays, sets
- Enforced by: review
- Supersedes: D-6

## D-12: A manifest states every key whose absence means something at its schema version

- Decided: 2026-10-08, in romamo/treaty#414
- Rule: At ManifestResponse 3.19 a command whose stdout is a protocol stream (mcp serve) says stdout: "protocol" and its protocol, with no output_schema or output formats, and every command no MCP server offers says mcp: false; the manifest and the MCP tool list share one predicate for the latter
- Why: From 3.16 a missing stdout means stdout carries envelopes and from 3.17 a missing mcp means the server may offer the command, so leaving them out would misdescribe mcp serve and mcp=False commands to a spec-reading agent
- Applies to: src/treaty/_manifest.py, src/treaty/_tools.py, src/treaty/_mcp_serve.py, manifest schema_version, mcp serve
- Enforced by: review; tests/test_manifest_protocol_mcp.py against the spec's schema

## D-13: mcp serve follows REQ-C-032 on shutdown

- Decided: 2026-10-08, in romamo/treaty#415
- Rule: mcp serve exits 0 with no envelope when stdin closes (or the client closes stdout); SIGINT exits 130 and SIGTERM 143, each with the envelope on the last line of stderr; a failure before serving keeps its envelope; the stopped_by and tool_calls result is no longer reported
- Why: The manifest says stdout: "protocol" for mcp serve (D-12), and REQ-C-032 defines what such a command does on a clean and a signalled shutdown; this reverses the exit 0 on a signal from #313
- Applies to: src/treaty/_mcp_serve.py, src/treaty/_app.py, mcp serve, signals, exit codes
- Enforced by: review; subprocess tests for stdin close and each signal
- Superseded by: D-18

## D-14: A person's confirmation has no flag

- Decided: 2026-10-08, in romamo/treaty#424
- Rule: ctx.attest, allowed by requires_person=True, is the one prompt no flag answers, --yes included; off a terminal it exits 4 with PERSON_REQUIRED and a suggestion naming no flag. requires_person implies interactive=True and mcp=False with no opt-in to serving it; the manifest says so in the description and mcp: false, and only --schema carries requires_person: true
- Why: Any answer an agent can pass as a flag lets it approve its own proposal (cloudfall-dev/cloudfall#25), a departure from REQ-C-005's --yes that a person-only step needs; an MCP server's stdin is its protocol, never a terminal, so a served command could only fail; ManifestResponse's CommandEntry rejects keys it does not define. It is a speed bump and a record, not a boundary: the boundary is a separate OS user
- Applies to: src/treaty/_prompt.py, src/treaty/_context.py, src/treaty/_command.py, src/treaty/_manifest.py, ctx.attest, requires_person, --yes, mcp
- Enforced by: review; tests/test_attest.py
- Superseded by: D-16

## D-15: A person-only command is not resumable

- Decided: 2026-10-09, in romamo/treaty#426
- Rule: requires_person=True with resumable=True is a RegistrationError, as requires_person on a passthrough command already is; a person-only command restarts from its confirmation
- Why: --resume-from is a flag, and resuming past the step that calls ctx.attest answers it without a person, which D-14 forbids; refusing the pair is small and fails closed, while guarding the resume needs the asking step recorded at run time
- Applies to: src/treaty/_command.py, requires_person, resumable, --resume-from, ctx.attest
- Enforced by: review; tests/test_attest.py

## D-16: A person's confirmation has no flag, and the manifest entry says so

- Decided: 2026-10-09, in romamo/treaty#431
- Rule: ctx.attest, allowed by requires_person=True, is the one prompt no flag answers, --yes included; off a terminal it exits 4 with PERSON_REQUIRED and a suggestion naming no flag. requires_person implies interactive=True and mcp=False with no opt-in to serving it; the manifest entry says requires_person: true (ManifestResponse 3.21, REQ-C-036) beside interactive: true and mcp: false, and a manifest listing such a command says schema_version 3.21 while one without stays at its earlier version; the description keeps its marker, and --schema carries requires_person: true too
- Why: cli-agent-spec v1.16.0 adopted treaty's design as REQ-C-036 and gave CommandEntry the key D-14 lacked, so an agent reading the manifest learns it from a key rather than description text; the rest of D-14 stands: any answer an agent can pass as a flag lets it approve its own proposal, and an MCP server's stdin is never a terminal. It is a speed bump and a record, not a boundary: the boundary is a separate OS user
- Applies to: src/treaty/_prompt.py, src/treaty/_context.py, src/treaty/_command.py, src/treaty/_manifest.py, ctx.attest, requires_person, --yes, mcp, manifest schema_version
- Enforced by: review; tests/test_attest.py against the spec's schema
- Supersedes: D-14

## D-17: A provided MCP tool may take the name of a command this run doesn't serve

- Decided: 2026-11-07, in romamo/treaty#453
- Rule: McpServe(tools=...) reserves only the names of the command tools this run serves (after McpServe(commands=) and mcp=False) and of the provided tools already seen; a provided tool named like a served command, another provided tool, or a requires_person command fails with MCP_TOOL_NAME_TAKEN. A command kept off the server never runs over MCP, but its name may answer for the app's own provided tool rather than UNKNOWN_TOOL
- Why: An app whose API-side tool registry shares names with its CLI commands could not serve it through treaty (a private app); the guarantee that matters, that an excluded command's handler never runs, holds, while the name-level UNKNOWN_TOOL promise of #281/#283 is given up except for requires_person commands, the one kind no agent may run (D-16)
- Applies to: src/treaty/_mcp_serve.py, McpServe, provided tools, mcp serve, MCP_TOOL_NAME_TAKEN, mcp
- Enforced by: review; tests for an allowed and a refused provided tool name over stdio

## D-18: --format alone picks how an error is written, whoever owns stdout

- Decided: 2026-12-25, in romamo/treaty#461
- Rule: A failure or a signal of a command whose stdout a protocol or a delegated tool owns (mcp serve, treaty-mcp, a passthrough command) is written in the resolved format like any other command's: the plain-text error under --format plain, the envelope on the last line of stderr in JSON mode; who owns stdout only picks the stream (stderr), never the form. The rest of D-13 stands: mcp serve exits 0 with nothing on a clean shutdown, SIGINT exits 130 and SIGTERM 143, and stdout and the exit codes don't change
- Why: REQ-C-031 and REQ-C-032 ask for the envelope in JSON mode only, and one rule for every command is the right design whatever an older caller parsed; JSON mode, the default off a terminal, is unchanged, so only a caller that passes --format plain and parses stderr as JSON sees a change, which ships as a fix in a minor release
- Applies to: src/treaty/_mcp_serve.py, src/treaty/_mcp.py, src/treaty/_app.py, mcp serve, treaty-mcp, passthrough, --format, signals, error envelope
- Enforced by: review; tests of each failure and signal under --format plain and JSON
- Supersedes: D-13

## D-19: A removed command is caught before release, by treaty audit --baseline

- Decided: 2026-12-25, in romamo/treaty#462
- Rule: A command removed without a prior deprecation is caught before release by treaty audit --baseline (exit 79 with --strict), not at app startup, and treaty asks cli-agent-spec to make REQ-F-075's criterion a check before release; introduced_in and deprecated_in go on each CommandEntry of the manifest once the spec's schema allows them (romamo/treaty#468), and until then they reach --schema only
- Why: A running app has no earlier surface to compare with (plans/1.0 04-D3), so the right fix is the spec's criterion, not a startup check; CommandEntry has additionalProperties: false without the two keys, so listing them earlier would fail the spec's schema
- Applies to: src/treaty/_audit.py, src/treaty/_manifest.py, treaty audit, --baseline, introduced_in, deprecated_in, REQ-F-075, manifest schema_version
- Enforced by: review

## D-20: A def handler stays first-class; REQ-F-049 is met by reporting unfinished async work

- Decided: 2026-12-25, in romamo/treaty#463
- Rule: A plain def handler registers and runs with no warning or error, in 1.x and after; no check refuses it at registration, opt-in or in a major version. REQ-F-049 is met by putting async work the handler left unfinished or never awaited in the envelope, for def and async def handlers alike (UNAWAITED_TASKS, and the forgotten-await warning of romamo/treaty#507), and treaty asks cli-agent-spec to word REQ-F-049's criterion that way
- Why: Every one of treaty's own built-in commands, and most handlers in apps, are plain def, so a registration warning or refusal would break or flood every app after 1.0; the harm REQ-F-049 guards against, work that never ran behind an ok: true, happens in both kinds of handler alike (a forgotten await answered ok: true in each on b60069c), so refusing def handlers would not prevent it
- Applies to: src/treaty/_command.py, src/treaty/_app.py, src/treaty/_aio.py, handlers, async def, REQ-F-049, COMPLIANCE.md
- Enforced by: review

## D-21: treaty may hook warnings.showwarning while a handler runs, and nothing else

- Decided: 2026-12-27, in romamo/treaty#525
- Rule: The one exception to DEVELOPMENT.md's No monkeypatching rule: while at least one run is inside its handler call, treaty may set the documented warnings.showwarning hook process-wide to see Python's coroutine-never-awaited RuntimeWarning and report it as UNAWAITED_COROUTINE (romamo/treaty#507), passing every warning on to the hook it replaced and restoring that hook when the last run leaves. No other global attribute is replaced at runtime, in src or tests, and the warning filters are never swapped
- Why: Python reports a forgotten await only through that warning as the coroutine is freed, and without context-aware warnings (the default 3.14 build) the documented hook is the only way to see it without swapping the process-wide filters; the cost, accepted on #525, is the detection gaps listed in docs/reference.md and Python's tracemalloc hint lines missing on stderr during a run
- Applies to: src/treaty/_unawaited.py, src/treaty/_app.py, warnings.showwarning, UNAWAITED_COROUTINE, REQ-F-049, monkeypatching
- Enforced by: review; tests/test_unawaited_coroutine.py

## D-22: A pre-release doesn't wait for macOS

- Decided: 2026-12-25, in romamo/treaty#499
- Rule: A pull request runs lint, tests, and the scaffold on Ubuntu only. macOS, Windows, and free-threaded 3.14t run on main, on the release commit and the tag of a stable release or a hotfix, and on a PR labelled full-ci, which a PR touching fd-1 interception, signals, file locking, paths, or Windows retries carries. The release commit and the tag of a pre-release (the rc lane) run the same without macOS
- Why: From 2026-12-23 to 25 GitHub had no macOS runner for about half of the macOS jobs, which were cancelled after 15 minutes, so 1.2.0rc8 and 1.2.0rc9 waited hours on a queue. An rc is where a problem may still be found; main runs macOS on every push, and a stable release still can't ship without it
- Applies to: .github/workflows/*, CI, the rc lane
- Enforced by: .github/workflows/ci.yml, skip-macos
- Supersedes: D-4

## D-23: treaty may register one gc.callbacks entry in the showwarning hook's window

- Decided: 2026-12-30, in romamo/treaty#555
- Rule: Refines D-21: while at least one run is inside its handler call, treaty may also append one callback to the documented gc.callbacks list, added when the first run enters and removed when the last leaves, under the same lock as the warnings.showwarning hook. It marks the collecting thread while a garbage collection pass runs, and the hook notes no never-awaited coroutine on a thread so marked, so a coroutine freed by the garbage collector is reported as UNAWAITED_COROUTINE in no run; every warning is still passed on to the previous hook. It replaces no attribute, and it is the one registration besides the showwarning hook; no other global is replaced or registered at runtime, in src or tests
- Why: The showwarning hook gets the warning's text, file and line but not the coroutine, so it can't tell which run created it; a coroutine run A left in a reference cycle is freed whenever the next collection runs, which may be inside run B's handler, and B's envelope then named a coroutine its handler never called. Marking collection passes keeps every run's envelope true, at the cost, already listed in docs/reference.md, that a coroutine in a reference cycle is caught in no run
- Applies to: src/treaty/_unawaited.py, gc.callbacks, warnings.showwarning, UNAWAITED_COROUTINE, REQ-F-049, monkeypatching
- Enforced by: review; tests/test_unawaited_coroutine.py

## D-24: An implement plan allows the whole of src/treaty/

- Decided: 2026-12-30, in shipmill/shipmill#2183
- Rule: The `- Files:` line of a triage verdict that sends an issue to an implementer allows `src/treaty/` and `tests/` as folders, each written with its closing slash, whenever the work changes the package; the plan's steps still name the modules it expects to change. Every other path the work needs is listed by name: docs, DECISIONS.md, pyproject.toml, uv.lock, .github/ and the rest. The reviewer treats a changed module the issue does not need as a finding. It holds for verdicts written after this entry; it widens no open pull request, and changes no other question: a contract change, a departure from an entry here, security and dependencies are asked or told as before
- Why: A fix here often reaches a neighbouring module (redaction, the envelope and records share walks), and a verdict that named one to three modules made the merge gate ask the maintainer about each further one, and again after each change to it: 13 scope questions on 8 pull requests from 2026-12-28 to 30, every one of the 11 answered taking the recommended option. The cost is that code no longer stops an agent from changing an unrelated module of the package; review and the tests do. Meant to last until shipmill can land such a file with notice (shipmill/shipmill#2183, accepted and waiting for its 1.0)
- Applies to: triage verdicts, Files:, allowed files, src/treaty/, tests/
- Enforced by: review
