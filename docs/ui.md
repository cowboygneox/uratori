# The built-in UI

Every deployment carries a small investigation surface at `/ui/`: the whole
library readable as written, the facts the server actually holds, and a
persisted activity log that answers "I sent a fact -- what did it cascade
to?". It is for the developer standing behind the firewall, not for a
product's end users; a host builds its own screens against the
[API](http-api.md) and treats this one as the engine's own gauge panel.

## What it shows

- **Definitions.** Every declaration of every kind -- figures, readings,
  projections, summaries, the filters, which have no
  version of their own, *and* the facts of a fact-taught world, so a trace
  bottoms out on the schema rather than on raw records. Each page shows the
  prose above the declaration, the version hash (the citation every value
  carries), the source exactly as written, and three answers: **moved by**,
  the server-computed closure to its leaves -- the fact kinds a change to
  which can move this number, and nothing else can;
  **built from**, the declarations it composes, one hop at a time; and
  **used by**, the reverse. Every page then shows its data for the chosen
  tenant -- a filter its matching records -- and drills to the
  record pages themselves. Every leaf under **moved by** is a fact kind, and
  that is the whole of it: a definition's numbers come from records, so the
  page can name the records and stop. (A leaf used to be able to be a tenant
  dial, carried with its current value beside the name, because "which dial"
  without "holding what" sent the reader elsewhere to finish the sentence.
  There are no dials.) For servable kinds the page also asks for the
  current answer. A reading's windows draw one column per **declared**
  statistic -- the column set is the definition's, stable even when a
  window is withheld, the band column sits beside exactly the statistic the
  band judges, and a declared `series` draws as bars in a column of its own.
  A window's date bounds carry **whose calendar** they are in wherever the
  answer has no single one: a calendar is a field on the subject's record,
  so two rows reading the same dates can be two different weeks -- and a
  figure's rows carry a *show work* button that expands, inline, that
  subject's worksheet (see below). A **bundle**'s page adds the slot
  table -- each address beside its member and any declared window spans --
  and its current answer is the tile itself: every member rendered under its
  slot name by the same code that kind gets standalone, each with its own
  `name @ version` provenance, because the bundle's hash is review-only and
  cites nothing.
- **Facts.** Per kind, what the server holds -- a kind the schema declares
  but nobody has pushed appears at zero, because "nothing collected" is a
  finding. Records page by key, search over key and record text, and each row
  expands to the whole stored JSON.
- **A record's page walks both directions.** Downward: the stored document,
  where every `group by` and `where` filed it, what is worked out from it. Upward,
  which is where a verification usually starts: every figure scoped to the
  record's kind answers with this record's rows (day and dimension cells
  included, each with its evidence one click away); every reading scoped to
  the kind answers with this record's windows, the same evaluation its own
  page runs narrowed to one subject (a live reading states the sentence its
  route answers instead of vanishing); every leaf figure that
  counts records of this kind says whether a stored value cites this one --
  "did not count it" is stated, not inferred -- with each citing row linking
  on to *its* record's page; every projection of the kind shows this
  record's row exactly as the page serves it, or says why it is not on it;
  and every **bundle** with a member about this kind lists as a tile, each
  such member rendered under its slot by the same blocks its kind gets
  standalone, narrowed to this record, with its own `name @ version` --
  members about other kinds, and the page-level summarise, arrive as stated
  sentences rather than another kind's rows.
  Long row sets cap, say the true total, and open a paged walk over every
  row -- the figure's own order for computed rows, subject order for
  citations, keyset-paged so a boundary neither drops nor doubles a row; an
  unavailable figure answers with its state rather than an empty table.
- **A value's worksheet.** `#/work/<figure>/<subject>` shows one stored
  value's own page -- a school-child's "show your work" rather than a flat
  roster of records. The title block prints the sentence, the stored value
  large beside its version, and, when the live re-derivation disagrees, the
  sentence saying so (a record moved since the pass that wrote the row).
  Below it, the working: a tree of the calculation as declared, each step
  its expression on the left and its value on the right, nested exactly as
  deep as the calculation is. Sets show what a narrowing removed; a sum or
  extreme shows every record it read, including the ones that carried no
  measurement and so contributed nothing -- present and stated, never
  dropped; a ladder shows every rung's verdict in order, matched, failed,
  unknown or not reached; an operand that is itself a stored value opens its
  own worksheet in place with a *work* toggle, or links straight to its own
  page. Every value on the page that cites another figure -- a "computed for
  this record" row, a "counted into" row, an arithmetic operand -- links
  here instead of to the figure's general definition page, because the
  reader followed one number, not the figure's whole population. Nothing on
  this page is computed by the browser: the tree, the notes and every
  display are rendered by the one evaluator the engine itself runs.
- **Activity.** One entry per engine pass, newest first, cause before
  effect: what arrived (written/deleted counts, the kinds covered, whether it
  was a full rebuild) and then the movements it caused, each one
  `before → after` in text frozen at the moment it happened. The true
  `changed` count travels beside the capped sample, and runs that did nothing
  are hidden behind a toggle that says how many it is hiding. The listing
  pages: "the newest 50 of 200" is a door, keyset over run ids back to the
  first kept run.

The run log behind the activity view is persisted server-side (`run_log`,
capped at 1000 rows per tenant, pruned on insert) and is recorded whether or
not the UI is mounted -- the question it answers is asked after the fact by
definition.

## Editing definitions

Where the deployment grants it (see the posture below), the UI carries an
**Editor** tab: the stored `.fig` source, editable in place.

- **The compiler is the assistant.** Every pause in typing runs the same
  compile a save would (`POST /ui/api/check`, a dry run); the page shows
  either the checker's refusal verbatim, pointed at its line, or what a save
  would change -- each declaration classified `new`, `changed` or `removed`,
  where `changed` tells the cascade's truth: editing a filter marks every
  figure whose plan hashes its text in, even though their own lines are
  untouched. Completion is served from what the world knows -- fact kinds
  and their fields, declared names -- plus the language's
  own closed word lists.
- **A save is a teach.** `PUT /ui/api/source` compiles and persists exactly
  the way [`PUT /definitions`](http-api.md) does, fact declarations and
  world adoption included. Every save names the text it edited (a
  fingerprint), so two editors cannot silently overwrite each other -- the
  later save is refused with the state of play.
- **The loop closes with a pass.** A save that moves stored state -- a
  figure's version, a grouping's spec -- leaves exactly the changed
  groupings and figures `behind-deploy` until one runs (their untouched
  neighbours keep serving; staleness is tracked per declaration, so the
  pass rebuilds only what moved), and the saved panel says so and offers
  "run a pass" per tenant (the same pass `POST /tenants/{t}/runs` performs,
  recorded in the activity log like any other). A save that moves nothing
  stored (a label, a reading) says that instead, because offering a pass
  for it would recompute nothing.
- **It is the repair path.** A stored source this build's compiler refuses
  (an upgrade across a language change) boots the server unready; the editor
  serves the refused text with the reason and saves the correction.

Without the grant, the Editor tab is absent, `GET /ui/api/source` still
answers (read-only -- with a compiling world it serves nothing the
declaration pages don't, and with a boot-refused one it is the only place
the stored text is visible, which is exactly when the repair needs it), and
the check, save, run and notebook routes answer 403 naming `URATORI_UI_EDIT`.

Definitions edited here live in the engine's own Postgres, exactly as if the
API had taught them. A host that treats a git repository as the source of
truth and re-teaches on deploy will overwrite UI edits at its next teach --
which is why editing is a per-deployment grant, not a default.

## The notebook

Beside the Editor, under the same grant, is the **Notebook**: a place to write
or change a definition, run it over the tenant's stored facts, and read how
every answer was reached. It runs everything the language declares except a
`fact`, which says what a record is rather than answering anything.

- **A run saves nothing.** The draft is compiled beside the taught definitions
  and evaluated by the same engine, in memory, over one read-only snapshot of
  the facts. No definition, value or activity entry is written, and the board
  keeps its own answers throughout.
- **The steps read from the records to the answer.** Each is a line of the
  definition with what it came to. The `group by` and each condition of the
  `where` give the count before and after, and open to the records they kept,
  the ones they left out and the field that decided it. A calculation is open already: its records with a
  running total, its arithmetic with the numbers written in, its band with the
  rung that answered. The step's number, or its answer, folds it away.
- **It says what recalculates the definition**, under the editor: each field
  that can move it, what that field decides and in which figure, whether time
  passing moves it, and everything that is recalculated in turn when it does. A
  kind whose every change recalculates everything, because other records are
  filed by it, is called out. This is read off the plan the engine recalculates
  by, over the whole library with the draft in it.
- **A run plays its steps back.** They arrive in order, counts falling and
  totals adding up, with the line each came from marked in the draft. It is
  the finished work shown again rather than live progress, takes a few seconds
  at most, and can be skipped or replayed. It does not play for somebody whose
  system asks for reduced motion.
- **What is served rather than stored is explained too.** A reading shows the
  buckets its window covered, then each statistic over them; changing the
  window asks the same run again. A projection's row shows how its record came
  to be on the page, its fields and figures, each computed value, and every
  flag that did or did not fire. A summary counts every row, not the page. A
  bundle runs as its members, at the windows it fixes.
- **A part can be run alone.** A draft holding only filters shows what each
  holds.
- **It points out what is easy to miss**: records that are nobody's, records
  a `!=` keeps because the field is not there, and records with no number.
- **A re-run says what moved**, against the previous run and against what the
  board answers today. Filters have no answer on the
  board; a reading over a `carried forward` figure is not compared, because
  reading one there would write to it.
- **"Edit here" copies something the draft reads into it**, where a change
  applies to this run only.
- **Saving is still the Editor's.** "Review and save" writes the draft into
  the library's text and opens it there, where the difference is shown before
  anything is stored. It asks first if the Editor holds unsaved changes.

A run may read 300,000 records; past that it is refused rather than run on a
sample, because an answer over some of the records is a wrong one. Live
readings are refused, as they are everywhere else.

## Security posture

The UI and its JSON (`/ui/api/*`) are **deliberately unauthenticated**. The
intended door is the network: a firewall, a private ingress, a VPN. That is
only a sound posture when it is chosen, so the default follows the token:

| `URATORI_TOKEN` | `URATORI_UI` | UI |
|---|---|---|
| unset | unset | **on** -- the API is open anyway |
| set | unset | **off** -- a token plus a silently open UI would leak everything the token guards |
| either | `on` / `off` | what you said |

`URATORI_UI` accepts `on/off/true/false/1/0/yes/no` (empty counts as unset);
anything else refuses to boot rather than guessing. Enabling the UI beside a
token is a deliberate split -- API callers authenticate, UI readers are gated
by network reach -- and turning it on does not loosen the API routes
themselves.

**Editing is a second, stricter grant.** `URATORI_UI_EDIT` follows the same
spellings and the same refuse-garbage rule, and defaults to on only where
the API itself is open -- an open server already accepts an unauthenticated
`PUT /definitions`, so its UI editing grants nothing new. Beside a token the
default is off: the API's writes are gated there, and a UI that could still
save would hand "redefine every figure" to anyone who can reach the port.
Granting it (`URATORI_UI_EDIT=on`) beside a token is for deployments whose
UI sits behind an authenticating proxy. The grant with the UI itself off is
refused at boot as the contradiction it is.

Be clear-eyed about what the read split already grants: the UI serves
*more* data than the token'd API does -- full definition source, the tenant
list, and the stored records themselves have no API equivalent at all. Anyone
who can reach the port can read everything, so "behind the firewall" has to
be true, not aspirational.

`/ui/api/*` is the UI's own contract, versioned with the page it serves, and
may change between releases without notice. Integrate against the
[documented API](http-api.md).

## Embedding it in another application

The page sends `Content-Security-Policy: frame-ancestors 'self'` by default:
nobody may iframe it. To embed it in the application hosting uratori, either

- **proxy it** -- serve `/ui/` under the host application's own origin
  through its reverse proxy, which makes the frame same-origin and keeps
  uratori itself off the public network entirely (the recommended shape); or
- **grant the origin** -- set `URATORI_UI_FRAME_ANCESTORS` to the embedding
  application's origin (e.g. `https://app.example.com`, or
  `'self' https://app.example.com`) and iframe `/ui/` directly. The value is
  pasted verbatim into the CSP directive.

There is no CORS configuration, deliberately: the page and its JSON share an
origin, so none is needed -- and its absence means no other site's scripts
can read these endpoints from a visitor's browser even while the UI itself is
unauthenticated.
