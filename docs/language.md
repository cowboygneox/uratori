# The definition language

Every number uratori serves comes from a definition written in this language.
There is no second way to compute one -- that is the doctrine the engine
inherits: one calculation system, clients that compute nothing, absences that
are never zeroes, and no cheap path that narrows a population.

This document is an authoring guide and a reference for `.fig` source: enough
to go from an empty file to correct definitions, and enough to review somebody
else's. Each section says what a construct does and, where it matters, what
the obvious alternative would have done instead -- almost every rule here
exists because the alternative compiles, runs, and puts a plausible number on
a screen.

Definitions compile against a [`Schema`](concepts.md) -- the host's one-time
declaration of which fact kinds exist, which field carries a record's name,
and which field carries its link. Source reaches the engine
over `PUT /definitions` (see [the HTTP API](http-api.md)), where a definition
that does not compile is refused whole, in the checker's own words.

---

## A first definition

A world of couriers and orders. Facts arrive as plain JSON records, each with
an identity -- a *kind* and a *key* -- and a body of fields
([Concepts](concepts.md) carries the full model, over this same dataset):

```
shop_courier "c1"  { "name": "Aki", "max_orders": 3 }
shop_courier "c2"  { "name": "Bo",  "max_orders": 1 }

shop_order "o1"    { "ref": "A-1", "courier_id": "c1", "status": "riding" }
shop_order "o2"    { "ref": "A-2", "courier_id": "c1", "status": "riding" }
shop_order "o3"    { "ref": "B-7", "courier_id": "c2", "status": "delivered" }
```

The correlations are already in the data -- each order's `courier_id` names a
courier's key -- but nothing yet says what those fields *mean*. That is what a
definition declares, starting with the world itself:

```
# Somebody who carries orders, and how many they are cleared for.
fact shop_courier:
    name name
    name as text
    max_orders as number

# One order, from pickup to doorstep.
fact shop_order:
    name ref
    ref as text
    courier_id as text
    status as text

filter shop_order.open where status != "delivered"

# How many orders this courier is carrying right now.
figure shop_courier.carrying:
    display "{shop_courier} has {value} orders in hand"

    select count(*)
    from shop_order
    where open
    group by courier_id

    band:
        when value > shop_courier.max_orders then "over"
        otherwise "ok"
```

Reading it back: count the orders that are open, one count for each courier.
`group by courier_id` says whose an order is -- `o1` and `o2` are Aki's, `o3`
is Bo's -- and `where open` leaves out the ones already delivered, which is
`o3`. So Aki reads 2 and Bo reads 0 -- a measured nought, not a blank -- and
the band turns each count into a word by comparing it against `max_orders`
**on that courier's own record**. Aki is cleared for three and holding two; Bo
is cleared for one and holding none.

That threshold is a fact, and it costs no declaration: it is a field on a
record, read for the subject the value is about. A threshold that is computed,
or that has history worth keeping, is a **figure** the band names instead. What
it is never is a control living outside the data -- the number that decides
whether a reader should worry is the last one that should be unciteable.

The `#` line above the header
is the figure's **explanation** -- attached by the compile, served wherever
the number is cited, and required. Push another order at the engine and Aki's
count moves; push `o1`'s delivery and it moves back. Nothing else needs
writing -- no invalidation, no recomputation schedule. The definition *is*
the behaviour.

Everything below is that example, taken apart and extended.

### What this has in common with SQL, and what it does not

It reads like SQL because most people who will read a definition have met SQL.
It is not SQL, and the difference is the point. A query is run when somebody
asks; a figure is **kept**, and has to be right the moment any record behind it
changes. So the language only lets you write what the engine can follow
backwards -- from one changed record to exactly the values it moves -- and what
costs the same to keep up to date however many records there are.

That is why a figure reads one kind of record, why every figure over records
has a `group by`, and why there is no join, no subquery and no `having`. Each is
refused with what to write instead, and [what is left out](#deliberately-absent)
says why.

---

## The shape of a file

Indentation is significant, Python-style, because the point of the language is
that somebody who does not write code can read a definition and say whether it
is right. Braces would cost a line of noise per block for no gain.

Keywords are **not reserved**. `from`, `filter`, `figure`, `where` and the
rest come out of the lexer as ordinary names and the parser matches on their
text -- a reserved word list is a thing that grows and then collides with
somebody's filter called `display`.

There is **no line continuation**. Every clause is one line. A `where` that
wants to wrap has a condition in it worth a name: see
[`filter`](#filter----a-condition-with-a-name). Words are written in lowercase.

Blank lines are free, between declarations and inside blocks alike. Directive
order inside a block is free too -- each directive may appear at most once,
except `flag` anywhere and a summary's `count` and `total`, and the parser
accepts them in any order -- so the house
style spends that freedom on legibility: single-line directives (`display`,
`unit`, `order by`, `limit`) first and adjacent, then a blank line before each
directive that owns an indented body.

The pieces:

- **Comments** run from `#` to the end of the line. A `#` inside a string is
  part of the string -- `label "waiting #1"` is not truncated.
- **Explanations** are comments doing the language's most important job: the
  run of `#` lines directly above a declaration is attached by the compile as
  that declaration's explanation -- the customer-facing definition of the
  number, a product surface rather than a code comment, served wherever the
  number is cited. Every `fact`, `figure`, `reading`, `projection` and
  `summarise` is refused without one, in these words: *"figure shop_courier.carrying has no
  explanation. Write `#` comment lines directly above the declaration -- they
  are the customer-facing definition, rendered wherever the number is cited,
  and a figure nobody can read is the thing this language exists to
  prevent. (A `# ----` rule line is a file banner, not prose.)"* A filter may
  carry one and is not made to. Three
  rules decide which lines belong. The run is unindented `#` lines, and may
  sit at most **one blank line**
  above the header -- the origin project measured what strict contiguity
  cost, and a third of its declarations rendered bare with their explanation
  stranded a single blank line up. **Two blanks** is a detached paragraph,
  and adopting it would attach prose the author never aimed here. And a
  **banner** -- a line of dashes (`# ----------`), a dash rule naming a
  file (`# ---- board.fig ----`), or a section rule with a dash run at both
  ends (`# ------------- reviews --`) -- is a rule line, not prose, and ends
  the run: the first is
  what a concatenating build writes between two `.fig` files, the last is
  what a long file draws between its own regions, and without the
  exception the declaration under either would adopt the rule above it as
  its explanation. (`# --- see the note below` is prose --
  the pattern is a *rule*, not any comment that starts with dashes.) The
  explanation is deliberately outside
  the version hash: rewording one must not fork a version and recompute every
  stored value. (The old spelling -- a triple-quoted docstring inside the
  block -- is refused at lex time with directions: *"a docstring. A
  declaration's explanation is written as `#` comment lines directly above
  it, not inside the block"*.)
- **Strings** are double-quoted, on one line, with `\` escaping the next
  character.
- **Numbers** are written `3`, `0.25` or `-2`. A length of time carries its
  scale: `30 days`, `1.5 hours`. It is held in seconds, so it can only stand
  beside another length of time, and a bare number beside one is refused.
- **Names** may contain dots, and the dot is meaningful. Every declaration is
  named `<fact kind>.<name>` -- `shop_courier.carrying` -- because a citation
  is `name@version` and the prefix says what the definition is about. Inside
  a query, a *bare* name is on the record being read -- a field, or a filter
  over it -- and a *dotted* one is not: it is another figure, a field on the
  subject's own record, or a filter over another kind.

**One namespace covers all seven declaration kinds.** Two definitions sharing a
name would make a citation ambiguous, so the checker refuses the second
whatever kind it is.

**Declaration order matters in one place**: a figure may only read a figure
declared before it. A cycle has no line number, and on a cold build the wrong
order stores a nought for everybody and never revisits it. The engine compiles
one source string; a host that keeps definitions in several `.fig` files
concatenates them (the library's `read_definitions` helper does so in file
name order), so which file sorts first decides what can be built on what --
a real constraint on naming, better stated than discovered.

---

## Seven declarations

| | Answers | Stores |
|---|---|---|
| `fact` | what a record of this kind carries | nothing -- it gates what may land |
| `filter` | a condition with a name, for use in any `where` | which records meet it |
| `figure` | one value per subject, or one for each stretch of time | values |
| `reading` | a statistic over stored values, or over records right now | nothing |
| `projection` | one row per record | nothing |
| `summarise` | one row about a whole population | nothing |
| `bundle` | which answers travel together in one request | nothing -- it composes |

Only a **figure** stores a number, and that single fact decides which
constructs may read a clock: a stored value computed from `now` is stale the
instant it is written and nothing would ever recompute it, because the clock
is not an event. Every number would be real exactly once. So `now` is fenced
by where the result may go -- a figure may never name it, and the constructs
that may name it store nothing.

---

## `fact` -- what a record is

```
# An order in the shop, as the provider last showed it.
fact shop_order:
    name ref
    url link
    ref as text
    link as text
    # Which courier holds it; absent until assigned.
    courier_id as text
    status as text
    placed_at as moment
    delivered_at as moment
    weight_grams as number
    rush as flag
    one dropoff:
        street as text
    many events:
        kind as text
        at as moment
```

The world, declared where the definitions that read it are declared. A host
may still teach kinds through the schema document instead ([Concepts --
The schema](concepts.md)); what it may not do is both -- a source that
declares facts refuses a schema that also declares kinds, because two
declarations of one world is where they drift. With facts declared, three
things happen that a kind list cannot do:

- **Every path a definition reads is checked.** Grouping by a field
  that does not exist, adding up a text, a projection binding
  `as date` over something that is not a moment, a filter testing a flag
  against a word it can never hold -- each was a silently empty bucket or a
  column of dashes in production, and each is now a build failure that names
  the field and lists what the record actually carries. (For predicates the
  quoting carries the claim: a bare `true` names a flag's value, a quoted
  `"true"` names a word a text field holds, and numbers are written bare so
  they compare in the bucket key's own spelling.)
- **A record must match the declaration to land.** The facts route verifies
  every written body; an undeclared field or a wrong type refuses the batch
  whole, by kind, key and field (see [the HTTP API](http-api.md)).
- **A reader can walk a number back to the schema.** Each fact is versioned
  and served with its fields and their prose, so the trace that starts at a
  figure bottoms out on a declaration instead of on arbitrary JSON.

### The shape

Named **bare** -- `fact shop_order:` -- where every other declaration is
`<fact kind>.<name>`, so a kind can never collide with a definition name.
There is **no `field` keyword**: a fact's body is its fields, so the word
would be noise on every line. A line whose second token is `as` is a field;
`name <field>` and `url <field>` are the two directives; `one x:` and
`many x:` open nested blocks. A field literally called `name` is still
writable (`name as text`) -- nothing here is a reserved word, in keeping with
the lexer's own rule.

### Structural only, on purpose

Four types -- `text`, `number`, `flag`, `moment` -- and nothing else, because
a fact describes the record as the provider shows it and every
*interpretation* already has a home. A correlation (`courier_id` names a
courier) is said where it is used, in a `group by`; what a number *means* (`effort`,
`count`) is the figure's `unit`. Writing either on the fact was
considered and refused: nothing in the records marks those fields as special,
and a `key of shop_courier` here would be the correlation declared twice.
`moment` survives that test because "this string is an instant" is a claim
about the value's form -- it is what makes `delivered_at - placed_at`
checkable and what an age filter needs.

`name` and `url` are directives pointing at fields rather than markers on the
field line, because they are rendering, not data: fields are hashed, these
are not, and a rendering choice written inline would look like part of the
field's semantics. Both are optional -- a kind with no `name` renders raw ids
(honest, and the checker still refuses to split a figure by it), and a
kind with no `url` serves linkless evidence.

### `one` and `many` -- nesting is cardinality

Blocks nest by plain recursion, and what they declare is not the provider's
payload shape but a **cardinality the checker can reason about**: a path
crossing only `one` blocks yields one value; a path crossing a `many` yields
every element. That single property is what each downstream rule branches on
-- a `group by` may cross a `many` (it flattens deliberately: any
account_id of any account), a `sum` or a `list` may not (each reads one value,
and across a list it would silently skip or first-win), a projection field may
not (a row's field holds one value), and an age may not (it reads one
instant). An `=` or an `is set` over a `many` is allowed and means *any
element*: `=` asks whether any element matches, which makes `!=` "no element
does" -- and, absent-satisfies-`!=` being the standing rule, a record with an
empty list passes a `!=` exactly as a record with no field does. A deeply
nested fact is usually the host
transcribing the provider instead of mapping it; allowed, and the flatter
mapping is house style.

**A list of scalars is not declarable.** No construct can read one -- a
condition compares one field against one literal and cannot test membership
-- and a declared-but-unreadable field would be a construct nobody has
checked. The same goes for an open JSON bag: the body a host pushes is the
body it authored, and what the provider sends but nothing reads is left out
of the mapping. That is the write-boundary spelling of "a field that is not
on a record here is a field not on disk".

### An absence is never an error

The declaration's claim is **known/unknown, not required/optional**. A record
may omit any field, or carry it as an explicit null -- absence means "nobody
said", exactly as it does everywhere else in this engine. What must not
happen is a *present* value the declaration cannot account for.

### Versioned, but downstream of nothing

A fact's version hashes its fields and their shapes -- not its prose, not
`name` or `url`. **No definition's version reads it**, for the reason
`keyed as` is not hashed: a fact schema decides what the checker permits and
what the write boundary accepts, never what the arithmetic produces. That is
the property that makes adoption safe -- a host that moves its kinds into
`fact` declarations moves no figure's hash and rebuilds no tenant's history,
and the test that pins this compiles the same definitions both ways and
compares every version.

---

## `figure` -- one value per subject

```
# In progress -- how many work items this person has actively underway.
figure team_person.wip:
    display "{team_person}'s work in progress"

    select count(*)
    from work_issue
    where active
    group by assignee_account_id through team_person.accounts.account_id

    band:
        when value >= team_person.wip_over then "over"
        when value >= team_person.wip_warn then "warn"
        otherwise "ok"
```

A figure is named `<fact kind>.<name>`, and the prefix is its **subject** --
the kind of thing it has one value for. It requires an explanation (the `#`
lines above it), a `display` template and a `select`. Then either it reads
records, and says which with `from`, `where` and `group by`; or it is
arithmetic over [other figures](#a-figure-over-figures), and has none of the
three. `unit` and `band` are optional.

Each clause is on a line of its own. They may come in any order; the one above is
the one people expect.

The `display` template is prose, written by convention with the subject's kind,
the second kind for a split figure, and `{value}` as placeholders --
`"{team_person} open in {data_connection}"`. Like the explanation it is stored
with the definition, where a host's data screen can show it, and like the
explanation it is deliberately outside the version hash.

### One figure, one question

A figure has one `from`, one `where` and one `group by`. There is never a
condition inside `count()` or `sum()`. So a rate is not one figure with two
conditions in it; it is two figures and a third that divides them:

```
# Orders delivered.
figure shop_courier.delivered:
    display "{shop_courier} delivered {value}"
    select count(*)
    from shop_order
    where status = "delivered"
    group by courier_id

# Orders given to this courier at all.
figure shop_courier.given:
    display "{shop_courier} was given {value}"
    select count(*)
    from shop_order
    group by courier_id

# The share of a courier's orders that arrived.
figure shop_courier.delivered_share:
    display "{shop_courier} delivered {value} of theirs"
    unit share
    select shop_courier.delivered / shop_courier.given
```

It is a few more lines, and each line is a number somebody can look at. When
the share looks wrong, the first question is which half is wrong, and both
halves have a name, a definition and a list of the records behind them.

### `from` -- one kind of record

One fact kind, and its fields are then written bare: over `from shop_order`,
`courier_id` is the order's. Writing `shop_order.courier_id` is refused, because
it would be read as a field called `shop_order` inside the order. A dotted name
is something that is not on the record: a figure, a field on the subject's own
record, or a filter over another kind.

There is no join. To use something another record holds, read a figure over
that kind, or follow a field to its owner with
[`through`](#through----whose-record-it-is).

### `where` -- which records

```
# Orders worth ringing somebody about.
figure shop_courier.chase:
    display "{shop_courier} has {value} to chase"
    select count(*)
    from shop_order
    where open and (weight_grams > 2000 or rush) and not placed_at younger than 1 days
    group by courier_id
```

Conditions are put together with `and`, `or`, `not` and brackets. `and` binds
tighter than `or`, as in SQL; `not` takes the one condition or bracket after it.

| Condition | Keeps a record when |
|---|---|
| `status = "open"`, `retries = 0`, `rush = true` | the field holds that value |
| `status != "done"` | it does not -- **including when it holds nothing** |
| `status in ("done", "lost")` | it holds any of them |
| `weight_grams > 2000`, `>=`, `<`, `<=` | the number compares; a record with no number is never kept |
| `estimate_seconds is set`, `is not set` | somebody has said something |
| `placed_at older than 20 days`, `younger than` | it is that old, in whole days |
| `rush` | the yes-or-no field says yes |
| `open` | the [filter](#filter----a-condition-with-a-name) of that name keeps it |

Every condition is about the record itself and a value written in the
definition. Comparing one field with another is refused (an age limit is the
one exception, [below](#age)), and there is no third answer: a condition is met
or it is not, and `not` keeps exactly the records the condition does not. SQL's
`null`, neither true nor false, does not exist here.

**An absent value satisfies `!=`**, deliberately: a record with no `status` is
not in status `"done"`. It has a consequence worth memorising --
`where estimate_seconds != 0` matches every *unsized* record as well. When the
question is whether a field has been filled in at all, that question has its
own form.

**An empty string is a value, not an absence**: `where status = ""` matches
the records somebody cleared, and `!= ""` does not -- though it still matches
records with no `status` at all, by the rule above. The rule is the same
wherever it is written: `when status == ""` in a projection's ladder fires for
exactly the records `where status = ""` would keep.

**`is set` asks whether anybody has said something**, and two decisions are
folded into it. **Nought counts as unset** -- providers routinely write `0` and
`null` into the same field for the same state, so honouring the difference
would move a coverage figure when an operator cleared a box rather than when
anybody estimated anything. (To tell them apart, write `= 0`.) An empty string
counts as unset too. A `false` counts as **set**, because somebody answered.

### Age

`older than` and `younger than` decide by how long ago a moment was, in whole
days. This is **the one clock a stored figure may read**. A wait measured to
`now` decays every second, but this does not: a record crosses the line once,
on a knowable day, and until it does the answer is unchanged. The question is
how long the crossing may go unnoticed, and the answer is *until the first pass
of the next day*: age is judged as of midnight UTC, and the first pass after one
refiles the records and recalculates whatever reads them. That only holds
because the limit is in days; the unit is fixed so the unsafe version cannot be
written. A record whose moment cannot be read is neither older nor younger.

Where the line is not the same for every record, it comes off a record --
either the one being tested, or its **owner**:

```
filter code_change.stale where updated_at older than grace_days
filter code_change.idle  where updated_at older than stale_days from repo_id through code_repo.id
```

The first reads a number the record already holds. The second looks the owner
up: each repository declares its own staleness, and the limit is a fact like
every other number. A record whose limit is missing, or that names two owners,
is not kept -- never a default, and never everything, because an owner nobody
has collected yet is a limit nobody has stated.

Changing the owner's record moves the line for every record under it, and
nothing about those records says so. So a write to a kind an age limit is read
from makes that pass a **full** one, exactly as a write to a kind named after
`through` does.

### `filter` -- a condition with a name

```
filter shop_order.open where status != "delivered"
filter work_issue.sized where estimate_seconds is set
filter work_issue.stuck where status_changed_at older than 14 days
filter code_review.approved keyed as code_change where was_approved = true
```

A condition used in more than one place is worth a name: `where open` says what
is meant, and changing what "open" means changes it everywhere at once -- every
figure that reads it gets a new version and is recalculated. It is never
required. `where status != "delivered"` in the figure is the same thing.

A filter holds **one** condition; they are put together where they are used. It
is named after the kind it tests, and is written without that name in a query
over the kind: `where open` over `from shop_order`. If a filter and a field
share a name, the bare word is refused rather than guessed at, unless the
filter is that field.

An optional trailing `label "still open"` names how to say it in a sentence. It
is prose, and never touches the version hash.

**`keyed as`** is for two kinds that describe one underlying thing under one
key -- a change, and the review record rebuilt from its events. The filter
above tests reviews and answers in changes, so a figure over changes may use
it:

```
# Changes that got through review.
figure code_repo.approved_changes:
    display "{code_repo} approved changes"
    select count(*)
    from code_change
    where code_review.approved
    group by repo_id
```

It has to be declared, because the failure it guards is silent: a condition on
records whose keys mean something else matches none of them, and the figure
reads nought for everybody. Every filter over one kind must agree about it. It
is not in the version hash: it decides what the checker permits, not what the
arithmetic produces.

### `group by` -- whose, and when

The first thing in a `group by` is the field that says **whose record it is**:
it holds the key of a record of the figure's own kind. Every figure over
records has one. Without it there would be one number for everybody, and any
record moving would move it for everyone at once.

A figure reads only the records its `group by` gives it. That is what makes an
edit cheap -- one changed order is one courier's business, or two if it changed
hands -- and it is checked rather than hoped for: nothing can be written that
reads somebody else's.

What is left out by it is worth knowing. A record whose field is empty, or names
nobody there is a record for, is counted for no one.

### `through` -- whose record it is

```
# Everything assigned to this person, under any of their accounts.
figure team_person.assigned:
    display "{team_person} assigned work"
    select count(*)
    from work_issue
    group by assignee_account_id through team_person.accounts.account_id
```

A record often carries a foreign id rather than the key of the subject a board
cares about: a work item names an account, and a person owns one or more
accounts. `through <kind>.<path>` files the record under whoever *owns* the
value. Without it a person's figure would be split by account, and anybody with
two logins would be two half-people.

The path is walked with lists flattened, so `accounts.account_id` means "any
account_id of any account". A value claimed by more than one owner counts for
every owner, deliberately: duplicated identity is a data problem a figure should
reflect, not silently pick a winner for.

### Time in a `group by`

```
# How long each change merged that day had been open.
figure team_person.time_to_merge:
    display "{team_person} time to merge"

    select list(merged_at - created_at)
    from code_change
    group by author_account_id through team_person.accounts.account_id, day(merged_at) in team_person.timezone
```

A time after the subject gives the figure one value for each stretch of time, a
**bucket**, instead of one in all. Seven lengths, sub-day through quarter:

```
minute(...)       2026-08-25T14:30      week(...)     2026-W35  (ISO weeks)
15 minutes(...)   2026-08-25T14:30      month(...)    2026-08
hour(...)         2026-08-25T14:00      quarter(...)  2026-Q3   (calendar quarters)
day(...)          2026-08-25
```

This is what makes a figure readable over a range: it is the property a windowed
[reading](#reading----evaluated-never-stored) requires of its source. A figure
kept by time cannot be split by a second kind as well, and cannot be read by a
projection, which has one value for a row.

**A coarser view is its own figure.** Monthly deliveries beside daily ones is
two figures -- two names, two explanations, two versions -- and each reads the
records directly: a month's value is the month's own records, never the days
added up. The length is in the version hash, because a month's count and a
day's mean different things.

**`in` names whose calendar**, and takes either shape:

- **`in team_person.timezone`** -- a field on the subject's record. This is the
  one to reach for whenever subjects genuinely differ.
- **`in "Asia/Tokyo"`** -- one calendar for everybody, written where a reader
  can see it. It is refused at compile time if it is not a real zone.

With neither, a day is a UTC day.

The calendar is the **subject's**, not the record's, and three things follow:

- **One record shared by two subjects can land on two different dates.** An
  08:00 UTC merge is the 25th in Tokyo and the 24th in Los Angeles, and it is
  not the engine's place to pick.
- **A subject with no usable calendar has no values.** Never UTC as a fallback:
  that would file their history under days they never worked, with nothing on
  the board to say so. `"PST"`, a typo and an empty string all count as none.
- **Moving a subject's calendar refiles their whole history**, and the records
  themselves do not move. So a write to a kind that carries a calendar makes
  that pass a full one.

The zone is applied once, to find the local time, and a coarser label is
calendar arithmetic on the local day -- so a month figure and a day figure over
one event can never disagree about which month its day was in. When the clocks
go back, the repeated hour's two passes share their labels and their records
share a value, which is the honest answer about an hour that happened twice.

**A stretch of time** names two moments instead of one, and the record counts
in every period between them, both ends included:

```
# What is planned to be worked in each week.
figure work_container.planned:
    display "{work_container} planned that week"
    select count(*)
    from work_issue
    group by container_id, week(start_date until due_date) in "UTC"
```

That is the right question about a *commitment*, where the single moment is the
right question about an event. Work planned from August to October did not
happen in August; it occupies eleven weeks, and a chart of what is in flight
needs it in all of them. A record missing either end is in no period, because a
plan with no end is one nobody has scheduled, and ends the wrong way round
produce nothing.

- `week(start_date until due_date) excluding weeks gone` drops the periods that
  have already passed, which turns a fact about a plan into a claim about the
  future: an item half way through occupies the weeks it has *left*. The period
  in progress is kept.
- `carrying overdue weeks` puts a stretch *entirely in the past* into the
  current period, and on its own keeps **only** those -- so overdue work can be
  drawn as its own quantity. Written after `excluding weeks gone`, the two
  together give the weeks a plan has left, or this week if it has none left.

The plural must match the length, because it is the only part of the clause
that tells a reader what is being dropped. Both make membership move with the
clock, as an [age](#age) does, and cost the same: the filing is as fresh as the
last pass, and the first pass of a new day redoes it. So both are refused on
anything finer than a day.

**One day of the month** is the last form:

```
# Deliveries on the first Monday of each month.
figure shop_courier.first_monday_drops:
    display "{shop_courier} deliveries, first Monday"
    select count(*)
    from shop_order
    group by courier_id, first monday of month(delivered_at) in shop_courier.timezone
```

`first` through `fifth`, `monday` through `sunday`. A record on that day is
filed under it, and a record on any other day under nothing at all. A fifth
Monday exists in some months only, and the others simply have no value.

### Splitting by a second kind

```
# Open changes per source.
figure team_person.open_mrs_by_source:
    display "{team_person} open in {data_connection}"

    select count(*)
    from code_change
    where open
    group by author_account_id through team_person.accounts.account_id, connection_id as data_connection
```

`connection_id as data_connection` gives a person one value for each source.
The kind has to be named because a source is a **second subject**, with a
record and a name of its own; without it every row would be headed by a raw id.
It must have a name field, and may not be the figure's own kind. A `group by`
takes the subject and one more thing, which is a time or a kind and never both.

**A pair exists while a record is in it.** Crossing every person with every
source would write a nought against pairs that cannot hold a record. So a pair
appears with its first record and goes with its last, as a day or a month does.
What `where` leaves out still counts as being there: a person whose records from
one source are all closed has a real `0` open ones from it.

Because `@` joins the two halves of a key, a record of a kind that figures are
about may not have `@` in its key: the write is refused, naming the record. A
record that *names* such a key in a field is counted for nobody, like one naming
anybody else who is not there.

### `select` -- what to work out

**Over the records the `where` kept:**

- **`count(*)`** -- how many. None is a real nought, not an absence.
- **`sum(weight_grams)`** -- a number on the record, added up. A length of time
  may not be summed: waits added together are not a quantity anybody asked for.
- **`list(merged_at - created_at)`** -- how long each one took, kept separately,
  with records missing either end left out. **`list` does not aggregate**:
  averaging here would throw away the only thing a range needs. Which statistic
  a reader wants is a question for the [reading](#reading----evaluated-never-stored).
- **`latest(updated_at)`, `earliest(updated_at)`** -- the most or least recent
  moment. The latest of nothing is nothing, not 1 January 1970.
- **`latest(value)`, `earliest(value)`** of a *number* -- what it was on the
  last or first record in the period. The time in the `group by` is what makes
  a record the latest, so there has to be one; ties go to the record key. See
  [on-change data](#on-change-data-carried-forward).
- **`mean(...)`, `median(...)`, `worst(...)`** -- over the records of one
  period, so only where the `group by` has a time. Without one the population
  would be everything ever collected, and the number would drift with the
  data's age.
- **`sum(<figure>)`** -- [another figure's](#a-figure-over-figures) value for
  each of the records, added up.
- **`spread(<figure>)`** -- the subject's own value of another figure, shared
  evenly over the periods its records occupy. A stretch of time makes it
  necessary: a record in five weeks counts in full in all five, which is right
  for a count and five times the truth for an amount of money. Evenly rather
  than by overlap, so the ends round up -- a bounded error, in the direction
  that never hides a peak.

**Beside those, or without them:**

- **A field on the subject's own record**, `shop_courier.max_orders`. It is read
  for the subject the value is about; another kind's is refused.
- **Another figure**, `team_person.wip`.
- **Arithmetic**: `+`, `-`, `*`, `/` and brackets, over numbers. **Division by
  nought answers nothing** -- never infinity and never nought, because a
  confident 0% over an epic with six of seven stories closed is the wrong answer
  this engine exists to avoid. Any absent operand makes the result absent.
- **`max(a, b)`, `min(a, b)`** -- of two values. **An absence propagates** here
  too: a missing value means *not computed*, never "the subject has none of it";
  the engine writes a real nought for anybody who genuinely has none.

A figure may not take a name its subject's record already has as a field: both
are read as `<kind>.<name>`, and one spelling answering two things is what this
language exists to refuse.

### The `when` ladder

```
# Whether this courier can be given another order.
figure shop_courier.room:
    display "{shop_courier} is {value}"
    select
        when count(*) >= shop_courier.max_orders then "full"
        when count(*) == 0 then "idle"
        otherwise "working"
    from shop_order
    where open
    group by courier_id
```

Rungs are tested in written order, first match wins, and the ladder must end
in `otherwise` -- without it a value can be missing because a case was never
written, which renders exactly like a value missing because the definition
says so, and only one of those is a claim.

**Six comparison operators and no `and`, `or` or `not`.** A ladder of single
comparisons explains as a list of clauses a reader can check. Two conditions
that must both hold are two rungs.

**A ladder stops on an unknown** rather than falling through. `otherwise` is
the bottom of the band, and banding a subject the engine has never computed
as *comfortable* is the confident wrong answer everything here is arranged
around avoiding. To say something *about* the unknown, use the two presence
tests -- `when shop_courier.max_orders is nothing then "no limit"`, and
`is something` -- which are never themselves unknown.

**A figure's ladder must return words**, from every rung. The words a ladder
can return are the only place arbitrary text exists in the language, so the set
of words a figure can produce is finite and listed in its own definition.

### Units

A figure's unit is **derived** wherever anything can derive it: a count is a
count, a list of times between moments is a duration, a ladder returns a
`level`, the latest of a moment is a `moment`. Everything else must say:

- **Arithmetic**, because `delivered / given` and `given - delivered` are the
  same two operands producing a share and a quantity, and 0.6 renders as "60%"
  or as "0.6" with no way to know which was meant.
- **A number off a record**, because the fact layer is structural on purpose:
  `weight as number` claims a shape and never a meaning.

```
# What this courier is carrying, in grams.
figure shop_courier.load:
    display "{shop_courier} is carrying {value}"
    unit count
    select sum(weight_grams)
    from shop_order
    where open
    group by courier_id
```

| Unit | For |
|---|---|
| `count` | a tally |
| `share` | a part of something, shown as a percentage |
| `duration` | time by the clock, in seconds |
| `effort` | working time, in seconds, always shown in hours |
| `days` | a number of days |
| `amount` | a quantity where size matters more than precision, like money, tokens or bytes |

**`effort` is not a synonym for `duration`**: 144,000 seconds is `1.7d` as a
duration and `40.0h` as an effort, because a working week is forty hours and
nobody means "one and two-thirds days" by it. **`amount`** is shown short:
`155` stays `155`, `1234.5` prints `1.2k`, `13412000` prints `13M`. It carries
no currency sign; what the number means is the host's to say.

A unit is refused where it can be derived: a second place to write it is a first
place for the two to disagree.

### A figure over figures

A figure with no `from` is arithmetic over other figures and over its subject's
own record. It has a value for whoever they have one for, and it is **grouped
the way they are**:

```
# Open changes, all sources together.
figure team_person.open_mrs:
    display "{team_person} open changes"
    select sum(team_person.open_mrs_by_source)
```

- **Figures with one value per subject** give one value per subject.
- **Figures kept by the month** give one a month: `site.actual / site.target`
  divides each month by the same month. A month one side has and the other does
  not is an **absence** -- never a nought, and never the next month along.
- **Figures split by the same kind** give one for each pair.
- **`sum(<a split figure>)`**, as above, adds the parts back up. A total and its
  parts then cannot disagree: there is one count, and this adds it.

Figures that are not grouped alike are refused, because there is no one value of
each to put side by side. So is reaching for a different month: there is no
"the month before" here. If you want the change between neighbouring periods,
that is a reading's [`delta`](#statistics).

A figure over records may name another figure too, and there are two ways,
meaning two things:

```
# The changes everything under this container adds up to.
figure work_container.effort:
    display "{work_container} effort"
    select sum(work_issue.effort)
    from work_issue
    group by container_id
```

`sum(work_issue.effort)` reads each *record's* own value of a figure about that
kind, and adds them. **One missing contribution makes the whole total absent**:
adding up whichever records happened to have a number is arithmetic over a
population nobody chose. A bare `team_person.wip`, beside a `count(*)`, is the
*subject's* own value.

**A figure may only read one declared before it.** That is also why it cannot
read itself, or be part of a circle.

### `band:` -- the word beside the number

```
    band:
        when value >= team_person.wip_limit then "over"
        otherwise "ok"
```

The second thing a figure answers: which of a few states its number is in.
It is part of the figure rather than a `level` figure of its own, because a
word on screen sourced from a definition the page never named -- found by
scanning the library for whatever banded this one -- is exactly the
untraceable number this engine exists to end.

**The threshold is a fact.** A rung compares against a literal or against
another **figure**, and never against a tenant dial. A dial was a number the
host set on a settings page, outside the fact stream, cited by nothing -- so
on a card where every figure could be traced to the records behind it, the
one part that decided whether a reader should worry could not be. Naming a
figure makes the threshold an answer like any other: computed from the
records that set it, carried forward across the buckets nobody moved it in
(see [on-change data](#on-change-data-carried-forward)), versioned, and
citable. A literal stays legal because a number written in the definition is
not a control outside it: the reader can see it, and moving it forks the
version like any other semantic change.

The rules that keep it a band rather than a second calculation hiding in the
same block:

- The only thing in scope is **`value`** -- this figure's own answer -- beside
  figures, fields on the subject's record and written numbers. Anything else
  would be a second calculation sharing the first one's name and version.
- A threshold figure must be about **the same subject, grouped the same way**,
  and answer in the **same unit**. A monthly number is judged against the same
  month's goal; days against days. A mismatch is refused rather than left to
  produce keys that never meet, which would band every row unknown and read as
  missing data. The unit rule is the same argument: both sides are numbers by
  the time the ladder sees them, so a duration judged against a count runs, and
  is wrong by 86,400.
- Every rung must answer a **word**. A rung answering a number would reach a
  screen as an unexplained integer in a column of words.
- A figure whose value is a word or a list **cannot be banded** -- there is
  nothing to compare, so every subject would fall through to the bottom rung,
  silently.
- **An absent threshold withholds the word**, exactly as an absent value
  does. A month before anybody set a goal has no goal, and a nought sits
  comfortably under every comparison.
- It is **evaluated when the figure is served and stored nowhere**: the
  ladder is pure over the value and the goals beside it, so a goal moving
  re-bands the board on the next request instead of forcing a rebuild. It
  *is* in the version hash -- a figure that starts banding differently is a
  different definition -- and that costs nothing, because no stored value
  hangs off it.

The figures a band names are tracked separately from the ones a calculation
reads, and the split is what makes the cheapness real: a goal moving
**re-serves** this figure without **rebuilding** it, and a host asking "what
must recompute when this figure moves?" must not be told about a band.

---

## On-change data: `carried forward`

Some of the world is recorded as **changes** rather than as states. A goal, a
staffing level, a price, a facility setting: one record each time somebody
moves the value, and nothing at all in between. The records are sparse by
nature -- a month nobody touched it has no record -- and every screen wants
the opposite shape, a value per month including the months nobody changed
anything.

Nothing below is about goals in particular. The pattern applies to any
on-change fact.

```
# One change to one setting, at one site, by one person.
fact setting_change:
    site_id as text
    setting as text
    value as number
    set_at as moment
    set_by as text

# The target in force each month: the latest one set within the month,
# carried across the months where nobody changed it.
figure site.target_month:
    display "{site} target"
    unit duration

    select latest(value) carried forward
    from setting_change
    where setting = "target_minutes"
    group by site_id, month(set_at) in site.timezone
```

One stream of changes can hold every setting there is; the `where` says which
one this figure is about.

**Which record is "latest" is not a second thing to declare.** The `group by`
already says `month(set_at)`; that field is when the change happened, and it is
the only ordering in sight. Naming it again would be a second place for the two
to disagree, silently. Ties break on the record key: arbitrary, but stable.

### What `carried forward` does

The buckets nobody changed anything in report the last change. With a target
of 30m set in February and 25m in June, and August the present month:

| Month | Value | Why |
|---|---|---|
| January | *absent* | nothing had ever been set |
| February | 30m | a change landed here -- an **anchor** |
| March, April, May | 30m | carried |
| June | 25m | a new anchor |
| July, August | 25m | carried |

**Before the first anchor there is an absence, never a nought.** Nothing had
been set, so there is nothing to report -- and a nought sits comfortably
under every threshold, so a band would have coloured January green for a
target that did not exist.

**Each carried row cites the change it carried from.** July's evidence is the
June record: its value, its `set_at`, its `set_by`. A carried bucket holds no
records of its own, so a naive chain would cite the empty bucket and dead-end
exactly where the reader started asking.

### Why these rows may be stored

The standing rule is that a stored value may never read a clock: the clock is
not an event, so nothing would ever recompute what it produced, and the value
would be real exactly once.

A carried row does not read one. Its contents follow entirely from the
anchors at or before its own bucket, so September's answer is the same answer
for ever once September exists -- **deterministic and time-invariant**. What
*is* clock-dependent is only how far the sequence has been extended, which is
an existence question rather than a value one. Splitting those two halves is
what makes materialising legal here where `now - requested_at` is refused,
and it generalises: before deciding something cannot be stored because it
moves with the clock, split it and check which half actually does.

Three events extend a carried figure, and **one implementation serves all
three**, so the rows are byte-identical whichever asked:

- **A fact landing.** The bucket it lands in becomes an anchor, and the carry
  is recomputed from that bucket *forward*. Buckets before it are untouched:
  a change entered late but dated in April rewrites April onward and leaves
  March exactly as it was. History is never rewritten by a later arrival --
  which is precisely the property that makes these rows safe to store. The
  one exception is a bucket the anchors no longer justify at all: re-date
  the *first* change from February to May and the rows before May are
  retired, because nothing carried into them any more and they would
  otherwise report a value that was never in force.
- **A pass.** Every pass extends every carried figure to the bucket
  containing the pass's own instant. The pass is the event that notices time;
  the clock never is one.
- **A read.** A read past the last pass works the missing buckets out, shows
  them and stores nothing, so a screen between passes is never told "never
  computed" about a value that has demonstrably been in force for months. The
  next pass stores them and recalculates what reads them.

Three code paths working these rows out would be three chances to disagree, and
every row would look plausible. A pass's **run report** names the figures it
carried, so "the pass ran and moved nothing" stays a different finding from
"the pass never reached this figure" -- which, for a construct whose whole
job is filling buckets nobody wrote records into, is otherwise impossible to
tell apart from outside. (The persisted activity log does not keep it yet;
the report on the response does.)

**Materialisation never runs past the present bucket**, whatever asks --
including a caller's `?at=`, which may narrow what is *reported* and never
moves what is stored. The sequence is resolved by the same resolver a
window's `over 1-6` uses, counted back from the present, so it cannot name a
future bucket, and a change dated next month is carried into nothing until
next month. (The bucket the future-dated change itself lands in is an
ordinary anchor and is computed like any other; what the carry declines to
do is fill the months between.)

`carried forward` needs records to anchor on, so it is refused on a figure
built from other figures: there are no records, no month somebody changed
something in, and nothing for the carry to start from.

**A carried grain finer than a pass can honour is refused.** Extension is the
pass noticing time, so a figure owing a new bucket every minute would get one
per sync and read as an absence in between. Fenced the way an age is
fenced to whole days: the unenforceable version is not written, rather than
written and left to disappoint. Carry at day grain or coarser.

`carried forward` is in the version hash: the same records under the same
calculation give two values without it and twelve with it.

### Comparing two sequences

```
# The median job length each month.
figure site.actual_month:
    display "{site} actual"
    select median(finished_at - started_at)
    from job
    group by site_id, month(finished_at) in site.timezone

# How far each month ran over or under the target in force that month.
figure site.gap_month:
    display "{site} gap"
    unit duration
    select site.actual_month - site.target_month

    band:
        when value > 0 minutes then "over"
        otherwise "ok"
```

Both are kept by the month, so the difference is too, and each month is taken
from the same month. They are matched **by the month itself, never by
position**: pairing the first of one with the first of the other would be right
until one started a month later, and then every number would be compared with the
wrong month, plausibly, for ever. A month only one side has answers an absence.

A band works the same way, against another figure kept by the month.

### Reading it back

```
# How the target and the work moved, month by month.
reading site.pace(range):
    display "{site} pace"
    select median, delta
    from site.target_month
```

Nothing here is special to carried data: a carried figure is an ordinary figure
kept by time whose periods happen to be dense, so every reading, window and
bundle rule applies unchanged.

---

## `reading` -- evaluated, never stored

A figure is stored; a reading is evaluated on demand. Everything else about
them is deliberately the same shape -- a mandatory explanation, a display
template, a version that is the hash of the semantics -- because the claim is
the same claim: this number has a written definition and you can cite it.

There are two kinds, told apart by what the `from` names.

### Windowed: over a figure's stored buckets

```
# How long this person's changes took to merge.
reading team_person.to_merge(range):
    display "{team_person} time to merge"

    band:
        when value > team_person.lead_time_goal then "over"
        otherwise "ok"

    select mean, worst
    from team_person.time_to_merge
    requires at least 3 values
```

`from <figure>` summarises a figure **kept by time**, over a window of its
buckets. There is no `where` and no `group by`: the figure already chose its
records when it was stored, and choosing again here would be a second
definition of the same population.

The rule that keeps a reading a definition rather than a function: **an
argument may narrow the population and may never change the calculation.**
`range` -- the only argument a reading can take -- picks which stored
buckets take part; the statistics, the minimum sample and the band decide
what the number *means*, so they are written here and hashed here.

At serving time a range is a **span of integer positions in the source
figure's own bucket sequence**, counted back from the anchor -- bucket 1 is
the bucket the anchor falls in, both ends inclusive. The sequence is
whatever the figure's `group by` says: `over 30` on a day-grained figure is
the trailing thirty days, on a month-grained one the last thirty months,
on a `first monday of month` one the last thirty first-Mondays. The
argument grammar is integers and nothing else -- **no units, no dates, no
calendar words** -- because the bucket rule changes what the number means,
and by the law above an argument may never do that. (Unit-suffixed spans
-- `1-48h`, `over ... in hours` -- shipped briefly and were retired: the
same reading meant two different things under two spellings of one
request. They now refuse, with directions.) Dates
appear in **answers**, never in questions: the engine resolves each span
to the concrete buckets it covered against the subject's calendar and
reports them on the window -- edges for a contiguous rule, the full bucket
list for a sparse one -- so "the last 6 months" is never the client's
guess.

The span forms, at the HTTP door and in a bundle member's `over` list
alike:

- `30` -- the trailing span, buckets 1-30 pooled into **one window**;
- `31-60` -- an offset span, the thirty before them, still one window;
- `each 1-12` (HTTP: `each:1-12`), or the bare `each 12`, which means
  `each 1-12` exactly as `12` means `1-12` -- sugar for the twelve one-bucket
  windows `1, 2-2, ..., 12-12`, **one window per bucket in order** (the
  nearest is spelled `1`, since a span starting at bucket 1 canonicalises
  to its bare bound), so a
  per-bucket comparison -- this month against each of the eleven before it
  -- is not twelve enumerated spans. It expands at the door: the sugared
  and enumerated spellings are indistinguishable downstream, duplicate
  check and hash included.

Every declared rule applies per window unchanged: the floor withholds a
thin window's statistics with the reasons named, the band bands each
window, the series returns each window's own points.

### The worked example: day, month, quarter

The driving shape is one event stream cut at three calendar grains -- an
order lands in its day, its month and its quarter -- and each cut is its
own declaration:

```
# Deliveries per courier per day.
figure shop_courier.daily_drops:
    display "{shop_courier} deliveries that day"
    select count(*)
    from shop_order
    group by courier_id, day(delivered_at) in shop_courier.timezone

# Deliveries per courier per calendar month -- the month's own records,
# not the days added up.
figure shop_courier.monthly_drops:
    display "{shop_courier} deliveries that month"
    select count(*)
    from shop_order
    group by courier_id, month(delivered_at) in shop_courier.timezone

# Deliveries per courier per calendar quarter.
figure shop_courier.quarterly_drops:
    display "{shop_courier} deliveries that quarter"
    select count(*)
    from shop_order
    group by courier_id, quarter(delivered_at) in shop_courier.timezone

# The month-by-month picture a goals screen compares against.
reading shop_courier.drops_by_month(range):
    display "{shop_courier} deliveries, month by month"
    select sum, series
    from shop_courier.monthly_drops
```

`?trailing=30` on the day reading is the last thirty days;
`?trailing=each:1-12` on the month reading is a year of month windows, each
summed, floored and banded on its own; `?trailing=each:1-4` on the quarter
reading is the last four quarters, year straddles handled by the calendar
because the labels are the calendar's (`2025-Q4`, `2026-Q1`). The three
figures agree by construction about which bucket an order is in, because
every label is derived from the same zoned day.

The source figure must share the reading's scope, be time-keyed, and store a
number -- a word and a moment are refused. An effort figure is not refused:
it renders through the same hours formatting the figure path already uses
(there is no working-day dial left to divide by), so `sum`/`series`/`delta`
over a day-bucketed effort figure prints "40.0h" the same way the figure
would, and a `band` on it scales its literals the same way a figure's effort
ladder does -- `2 days` still means forty-eight hours of working time. An
amount figure is not refused either: a board's trailing spend is exactly
`sum`/`series`/`delta` over a day-bucketed amount figure, and every one of
those renders through the same compact, abbreviated formatting the figure
path uses, with no tenant dial in the way an effort used to have. `band on
sum` over an amount reading takes a plain number as its threshold -- an
amount has no scale words the way a duration does (`3 days`), so there is
nothing to convert. And **a reading may only read a figure**, never another
reading: composing them is how a team number becomes a mean of means,
weighting each person equally instead of each record.

### Live: over records, right now

```
# Review asks waiting on this person right now.
reading team_person.pending_reviews():
    display "{team_person} pending reviews"

    band on count:
        when value > team_person.queue_limit then "over"
        otherwise "ok"

    select count(*), worst(now - requested_at)
    from code_review_request
    where pending
    group by reviewer_id
```

`from <fact kind>` measures records as they stand at the moment of asking, and
then the clauses are a figure's. This is the one construct that may measure to
`now`, and it is safe because nothing is stored: whether an ask is outstanding
is decided by things that *happened*, and only the wait itself runs to `now`.
Splitting those two halves is the trick, and it generalises -- before deciding
something cannot be a definition because it moves with the clock, split it and
check which half actually does.

A live reading takes **no argument**: there is no range because nothing is
stored to pick from, and `()` is what says so. Written `(range)` it would
accept a window, ignore it, and return today's answer under a heading saying
thirty days, so the checker requires the two to agree. Its `group by` names the
subject and nothing more, and it measures exactly one length of time, though it
may take several statistics of it. To count records and nothing else, write a
figure.

> **Honesty note.** Live readings compile, are checked, and are versioned,
> but the standalone engine does not yet serve them: `answer()` raises
> `NotImplementedError` for a live reading, and the bulk results surface
> skips them. The construct is documented because it is part of the language
> and its rules are enforced today; the serving path is the missing half.

### Statistics

A closed vocabulary, not an expression grammar: `mean`, `median`, `worst`,
`sum`, `count`, `per_bucket`, `percentile`, `series`, `delta`. Each is a claim
about a distribution that a reader has to be able to check against the
evidence, and an arbitrary formula is not checkable by anybody not already
reading the code. They are written
in the `select`, with commas between: `select mean, worst`. Over records they
say what they measure, as `worst(now - requested_at)`.

- **`percentile` names a rank, so it reads as words.** `percentile 90`,
  not `percentile(90)`. Every other statistic is a plain claim about the whole
  distribution; this one is a family of claims indexed by a number, so the rank
  is part of its name. The rank is a whole number from 1 to 99: 100 is what
  `worst` already names, and 0 is the minimum nothing has asked for.

  ```
  reading room.turnoverP90(range):
      display "{room} p90 turnover"
      select percentile 90
      from room.turnover
  ```

  The value is the **nearest-rank** value, never an interpolation: the
  sample's values, sorted, at position `ceil(rank/100 * n)` counting from
  one. A reader auditing a p90 can point at the one record it came from --
  the interpolated variants some libraries default to answer a number no
  record holds, which is a claim of the same shape a formula language would
  make, and this vocabulary exists to refuse. Over an **empty window** it
  answers nothing rather than nought, following `median`. It is placed with
  the other distributions everywhere that matters: refused over a `count`
  figure for the reason `mean` is, refused beside a `sum`,
  and bandable like `median` is. One reading declares at most one
  `percentile`, the same rule `series` and `delta` keep, because the
  response carries one `percentile` field.

- **`per_bucket` divides by the window; `mean` divides by the evidence.**
  This is the distinction to get right before reaching for either, because
  both are honest, they are usually different numbers, and neither is a
  default.

  A bucket with nothing in it is never written, so a figure's sequence is
  sparse by nature: a week somebody worked three days of holds three
  buckets. `mean` averages those three -- "on a day they were at it".
  `per_bucket` spreads the total across all seven the span asked for -- "per
  day of the week". At three of seven covered they differ by more than a
  factor of two, and only the definition can say which question was meant.

  The divisor is `buckets_requested`, which the window already reports beside
  `buckets_covered`, so the division a reader would otherwise have to take on
  trust is one they can check against the very response that carried it.

  It is the one distribution statistic **allowed over a `count` figure**, and
  for the reason the others are refused: the objection to `mean` over daily
  counts is that it is a mean per bucket wearing a per-record label, and this
  one says per bucket in its name. Over an **empty window** it answers
  nothing rather than nought -- it follows `mean` there and not `sum`,
  because a rate with no evidence under it is a claim nobody can make, and
  `0.0` is the worst way to make it: real, bandable, and indistinguishable
  from a measured nought. It is refused over a **live** reading, which has no
  window of buckets to spread anything across.

  ```
  reading team_person.throughput(range):
      display "{team_person} per bucket"
      select per_bucket
      from team_person.volume
  ```

  The display says "per bucket" and not "per day" deliberately: the grain is
  whatever `team_person.volume` is kept by, and a reading that
  hardcodes a grain its source does not have is the wrong-label mistake this
  statistic exists to avoid. Name the grain where the figure fixes it.

  It may not sit beside a `sum`, for a sharper version of
  the reason the distributions may not: `per_bucket`'s numerator *is* that
  sum, so the two are one quantity under two names, and the third number a
  reader gets by dividing them is the length of the window. Two readings, if
  both are wanted.

- **`sum` is why a count figure can be read at all.** The distribution
  statistics are refused over stored counts, because a mean of them is a
  mean per *bucket* wearing a label that says per record -- a plausible
  number of roughly the right magnitude, which is the worst kind of wrong.
  A sum of nothing is nought, and nought renders; a mean of nothing is
  unknown.
- **`count` is live-only**: a windowed reading already reports its sample,
  and for a count figure the two are *different numbers* -- the sample is
  the buckets that contributed, not records.
- **`series`** returns the per-point values rather than a scalar, **one
  point per bucket of the figure's own sequence** -- days of a day figure,
  months of a month figure, first-Mondays of a selective one. It exists so
  a sparkline is a definition's answer rather than the client slicing a
  range into ten and computing ten means. A bucket's point follows the
  bucket's shape: a `list` bucket's point is the mean of its own records,
  a `count` bucket's point is the count. A bucket that stored nothing is a
  hole, never a nought. One reading declares one series. A coarser
  view is its own figure. A **minute-grain figure refuses `series`
  outright**: over a sparse figure a minute bucket holds one record, so
  the point *is* the record -- the raw collection the payload exists to
  withhold.
- **`delta`** is the change into each bucket of the range: one cell per
  bucket, in the same order and count as a series, so the two draw against
  one axis. n buckets produce n-1 changes, and the cell that has none is the
  **oldest bucket in the range** -- it has no predecessor inside the window,
  and the answer says so rather than omitting the bucket. That absence is
  the whole discipline of the construct. The tempting fix is to fetch the
  bucket *before* the window and difference against it, which produces a
  fuller chart and a number the response cannot account for: one of its
  values would be about a bucket the response does not contain, and a reader
  checking the answer against its own evidence would come up short.

  A hole breaks the chain in **both** directions: the change into a missing
  bucket and the change out of it are equally unknowable. Bridging the gap
  -- differencing March against January because February is missing --
  reports a two-bucket movement in a column headed per-bucket, and does it
  exactly where collection was patchy. A flat run reads a real nought, which
  is a finding ("it did not move") and not the same as not knowing.

  It is allowed over a **count** figure, where the distribution statistics
  are not: a mean of daily counts is a mean per day wearing a per-record
  label, but the change from one day's count to the next is a claim about
  days, which is what the buckets are. It is refused over a **live** reading
  (nothing is stored to difference, so it would answer an empty list under a
  heading promising a trend), twice in one reading (a response carries one),
  and under a **band** -- a band compares one number and a delta is one cell
  per bucket, so every row would band unknown for ever, which reads as
  missing data rather than as a broken definition. It is refused over a figure keyed by
  **minute or 15 minutes**, for the reason a minute-grain series is: a
  delta's cells *are* its source's buckets, and it has no grain to group
  them to, so ninety days of quarter-hours would be 8,640 cells on the wire
  -- the raw collection the payload exists to withhold. There are
  deliberately no stride or offset variants either; each would be a second
  spelling of a question nothing has asked.

  `delta` is what closed this language's oldest gap. A trend had been listed
  as missing for as long as there were readings, on the reasoning that the
  server could compute one over a reading's answer. That reasoning was wrong
  in the usual way: the number still reaches a screen, it just arrives with
  no definition claiming it and no version citing it.
- **A sum may not sit beside a distribution**: two numbers a reader can
  divide produce a third that no definition claims.

### `requires`

```
    requires at least 3 values
```

A precondition on the sample, not a filter on it. When it fails, **every
statistic is withheld together** -- a worst case printed alone is by
construction the outlier -- and the response names which requirement fell
short, instead of a dash whose reason lives in a constant nobody can see.

Unwritten, a windowed reading with a distribution statistic gets a default of
**at least 1 value**, injected into the plan and hashed exactly as a written
clause would be -- a floor applied at read time would let two engines render
the same version differently. So an unwritten minimum withholds only over an
empty window, and still says so. A sum takes no default, because a sum of
nothing is a real nought; a live reading takes none, because an empty queue
is a real count of nought pending, not a shortfall. Write the clause to raise
the floor.

### `band`

```
    band:
        when value > site.target_month then "over"
        otherwise "ok"

    band on sum:
        when value < site.quota_month then "under"
        when value < site.stretch_month then "met"
        otherwise "beaten"
```

The same ladder a figure bands with, one stratum along -- `value` is the
statistic being judged, and the thresholds are figures or literals. Declared
in the definition rather than applied by the reader, because banding in two
places is how a card reads one word while a sort weighs the same subject
differently, with list order the only symptom.

`on <statistic>` names which statistic the verdict is about -- the mean when
unwritten, and the named one must be one the reading actually calculates
(including the default: a band over a worst-only reading colours nothing, and
a permanently wordless row reads as missing data rather than a broken
definition). It cannot name `series` or `delta`, which are a cell per bucket
rather than a number.

**A threshold figure is read over the same window, through the same
statistic.** `on sum` bands the window's total, so the goal is totalled
across the identical buckets; `on mean` compares mean against mean. Any other
rule compares a span against a point -- six months of deliveries beside one
month of target -- which reads plausibly and is wrong by the length of the
window. It follows that the goal must be **time-keyed at the source figure's
own grain**, and the checker refuses anything else: a window is a span of
that figure's buckets, so a goal cut a different way has labels the window
never selects. A **live** reading has no window at all, so its threshold is
one value per subject and a sequenced figure is refused there.

There is no direction: it was a second vocabulary for what the comparison
operator already says.

**A threshold about a span of time says what scale it is written in.** Where
the figure being judged answers a `duration` or an `effort` -- both stored in
seconds -- a rung writes `when value >= 6.5 days`, or, reading a record,
`when value >= shop_courier.max_minutes minutes`. The scales are `seconds`,
`minutes`, `hours`, `days` and `weeks`, each a plain multiple of a second.

This is the one clause the retired `band low against <dial> in minutes` had
that was worth keeping, and it was removed with the dial on the argument that
a figure carries its own unit for the checker to compare. That is true when
the threshold *is* a figure, and false of both roads that replaced the dial
for the common case: a fact field is structural by design (`max_minutes as
number` claims a shape and never a meaning) and a literal claims nothing at
all. So a duration in seconds could be judged against a number meaning
minutes and be wrong by sixty for ever -- the dial's exact failure, on the
path this guide recommends.

The scale is refused on any other unit, by the rule the rest of the language
follows: declare what a reader downstream would otherwise get silently wrong,
never what the declaration already says. A count of deliveries is a tally,
and `3 days` beside it is a second claim about what the number measures. It
is also a *spelling* rather than a semantic -- folded to seconds before
anything is hashed -- so `168 hours` and `7 days` are one definition with one
version.

What is hashed is the ladder itself, and `on` unless it is the default.

---

## `projection` -- one row per record

```
# One row per work item: its key, its age, and the sentence it earns.
projection work_issue.item:
    order by age_days descending
    limit 300

    field:
        key = key as text
        status_changed = status_changed_at as date
        active = active as flag
        epic_start = start_date from container_id through work_container.id as text

    value:
        age_days in days = days from status_changed to now
        stuck in count =
            when active == 0 then 0
            when age_days >= 14 then 1
            otherwise 0

    flag issue-long-wip when stuck == 1:
        label "Stuck {age_days}"
        detail "Has not changed status in {age_days}."
        action "Pick {key} up or put it down."
        severity attention
```

The only construct that may read a clock **and** produce prose, and it is
safe with both for one reason: **it stores nothing**. A row is assembled when
somebody asks, at one instant passed in by the caller -- never "the current
time" read per row -- so one instant reaches every row and a page cannot
disagree with itself.

**It aggregates nothing.** No counting its own rows, no averaging a column --
`count`, `sum`, `list` and the extremes are all refused here. Those are
figures, and offering them in a projection would be a second way to compute a
number this engine claims has exactly one. One row about the population is a
[summary](#summarise----one-row-about-the-population).

### `from` and `where` -- the population

Without a `where`, every record of the projection's kind gets a row. With one,
the page is a declared population:

```
# Everything in flight, plus anything sized enough to plan.
projection work_issue.board:
    from work_issue
    where active or sized

    field:
        key = key as text
```

It is the definition of *on the page*, written where a reader can check it --
so which records get a row is part of the projection's version, and changing
what a filter it names means moves the version too.

The conditions are a figure's, with two differences:

- **`from` is the projection's own kind**, because a row is one record. For a
  row for each of another kind, name the projection after that kind.
- **No ages.** Records are filed by age once a day, and a page has no stored
  number to recalculate when they are, so it would show yesterday's rows. Leave
  rows out by a value the row works out for itself:
  [`omit`](#omit----a-row-level-gate).

What a `where` looks up is stored state, so serving is gated the way a figure
is: if the records have not been filed under this definition yet, the page
answers `behind-deploy` or `never-computed` until the tenant's next pass, rather
than an `ok` page with rows silently missing. Only what this page reads is
compared, so a deploy that changes something else holds nothing. (A kind with no
records at all answers `nothing-collected` first.) A population that matches
nothing is served `ok` with no rows -- records were collected, and the empty
page is the truthful answer.

### `scoped by` -- one page, asked for

A caller asking for "the five longest turnovers, for this room, this month"
already knows whose page they want and which period, before a single row exists.
`scoped by` says which two fields answer that:

```
# The five open changes, for one repo and one month.
projection code_change.oldest_by_repo_month scoped by repo_id, month(created_at):
    from code_change
    where open

    field:
        key = title as text
        opened = created_at as date
    order by key ascending
    limit 5
```

Asked as `GET /tenants/{t}/results/code_change.oldest_by_repo_month
?subject=<repo id>&trailing=3-3`, this answers one page: the repo's third month
back, narrowed further by the `where`. The window names one period, so it is
written as a position, not as a reach: `trailing=1` for the period the anchor
falls in, `trailing=3-3` for the third back. A bare `trailing=3` is the *last
three* everywhere else in this language, and it means the same here -- which is
three pages, so it is refused rather than quietly served as one. Also refused:

- **No `?subject=`, or more than one.** A scoped page has no whole population to
  fall back to, and pooling several subjects is a reading's operation.
- **Any window that is not exactly one period.** Six weeks side by side is six
  requests.

Exactly two parts are allowed: whose page it is, and a `week(...)`,
`month(...)` or `quarter(...)`. The period may not name a subject's own calendar,
because a bare `?subject=` id is not a stored record -- there is nothing to read
a zone off -- so every scoped page is cut in UTC.

What a page is scoped by is part of the projection's version. A summary over it
is about *this* page's population, as a summary always is: the rows the request
named that the `where` kept, never the whole kind's.

### `field` -- values off the record

`<name> = <path> as <type>`, where the type is `text`, `date`, `number` or
`flag`. **The type is required**, because a string is mute in the way an
integer is: `date` is what lets a span know a value is a moment, `flag` is
what lets a condition test a boolean without comparing against the string
`"true"`. Inferring from the shape of one record's value would classify an
epic with no due date differently from one with a date, under the same
definition.

**A join** reads a path off a related record:
`epic_start = start_date from container_id through work_container.id as text`
-- find the `work_container` whose `id` matches this record's `container_id`,
and read `start_date` off it. The `through` phrase is byte for byte the one
a `group by` uses, so a reader who has learned one has learned both. **Anything
other than exactly one match is nothing**: a `group by` resolves a relation to
every owner on purpose, but a field holds one value, so the choice is between
picking a winner and admitting there is no answer -- and picking the first in
sorted order would be stable and still a fabrication, about the wrong record.

### `read` -- stored figures, per row

```
# One row per person: the number, and the word beside it.
projection team_person.card:
    field:
        name = display_name as text

    read:
        wip = team_person.wip
        wip_band = band of team_person.wip
```

`<name> = <figure>` binds a stored figure's value for this row's subject --
which is why the figure's scope must be the projection's kind: a projection
over one kind asking for a figure scoped to another would look every row up
under an id from a different space and find nothing, a column of dashes for
ever. Figures kept by time, or split by a second kind, are refused for the same
one-value-per-row reason.

`band of <figure>` binds the *word* the figure's own `band:` block answers,
as a `level`, derived at serve time from the value and the goals that
figure's band names. It is
a second spelling rather than a binding that appears automatically beside
every read, because a name in scope that appears nowhere in the text is the
thing this language is arranged against -- and it is refused over a figure
that declares no band, where every rung testing it would stop and every flag
gated on it would silently never fire.

### `value` -- derived per row

The figure expression language again -- arithmetic, `max`/`min`, ladders --
over the row's own bindings, plus the one construct legal only here:

```
        age_days in days = days from status_changed to now
```

**A threshold here is a `read:`**, not a dial. A row value or a flag
condition comparing against a number that varies binds the figure holding it
above and compares against that column; a number that does not vary is
written where the reader can see it. A dotted name that names no figure is
refused with the rewrite, for the reason a band's was: a dial moved which
rows earned a flag with nothing in the row to say so.

`days from <moment> to <moment>` is signed calendar days between two
instants, either of which may be `now`. It is the clock, and the rule the
clock has always had is that a *stored* value may not read one; a projection
stores nothing, so the question does not arise. Days rather than seconds
because a written threshold about an age is written in days -- "fourteen" is
what somebody says -- and the first definition that forgot to divide by 86,400
would compare seconds against days and read as never crossing. Signed, so "overdue by three" and "three days left" are one
expression. Both ends must be moments -- a `date` field, a `moment` read, or
`now`.

A value declares its unit before the `=` (`in days`, `in count`, ...) for the
reason arithmetic in a figure does. A ladder returning **words** must not
declare one -- its unit is worked out -- and a ladder returning **numbers**
must, or the renderer prints "77.5 late" where the definition meant "78d". A
ladder's rungs may sit on the following lines, indented.

### `flag` -- a sentence a row earns

```
    flag issue-long-wip when stuck == 1:
        label "Stuck {age_days}"
        detail "Has not changed status in {age_days}."
        action "Pick {key} up or put it down."
        severity attention
```

The construct this language was most reluctant to add. Half of what a status
screen produces is not numbers but *conditional prose*, rendered from the
same values the bands read, and leaving it in the host would mean a row's
*reason* lived somewhere its *number* did not.

What keeps it a template rather than a language: substitution, and one plural
form. `{name}` prints a bound value, rendered by the server in the value's
own unit; `{count|change is:changes are}` picks a form from the same binding
it prints, so a sentence cannot pluralise on one number and print another.
No expressions inside a placeholder, no formatting directives -- anything a
sentence needs computed is a `value`, named and checkable beside the flag
that reads it. A placeholder naming nothing the projection binds is refused
at compile time.

The `when` condition is one comparison or presence test, never a conjunction
-- two conditions that must both hold are a ladder `value` tested here by its
word. A condition over an unknown does not fire the flag. The flag's name is
hyphenated (`issue-long-wip`); it is the kind a screen groups by. `label`,
`detail` and `severity` (`info` or `attention`) are required; `action` --
what to do, in the imperative -- is optional, because most flags have nothing
to ask for and inventing an imperative puts a to-do on a page whose value is
that every row is actionable. A projection may declare several flags.

Unlike every other piece of prose in the language, **a flag's templates are
in the version hash**: a figure's display describes a number that did not
move, but a flag's sentence is the whole content of that row.

### `omit` -- a row-level gate

```
    omit when parked == 1
```

`omit when <comparison>` drops a row when the condition holds, at the moment
the row is assembled. It exists for the one narrowing a `where` cannot say
here: a population that moves with the clock. A `where` looks up how records
were filed, and one filed by age is as old as the last pass -- which is why ages
are refused there. The
gate reads the row's own computed values instead, at the same single instant
every value reads, so "starts more than thirty days out" is decided fresh on
every ask and can never be stale.

The example names a `value`, not a raw span, on purpose. A gate is usually
several judgements -- too far out, *and* nobody working it, *and* nothing
delivered under it -- and the condition grammar refuses conjunctions, so the
judgement lives in a ladder `value` (`parked`) whose rungs a reader can
argue with one at a time, and the gate tests its word. A raw
`days_until_start > 30` is the shape review rejects on sight: a start pushed
to next quarter with the due date left behind is the common data error, and
a start-only gate hides exactly the row that needs attention.

An omitted row is off the page *and out of the summary* -- the counts are
over the rows a reader can see, for the same reason a `where` removes its
records from them. The gate runs before the summary, the sort and the limit.

The condition is one comparison or presence test, never a conjunction, like
a flag's `when`: two conditions that must both hold are a ladder `value`
tested here by its word. **A condition the engine cannot answer keeps the
row.** A flag's unknown does not fire because a flag is a claim; the gate's
unknown does not drop because dropping on the absence of evidence would
narrow the population by a cheap path, and a page quietly short one row
corrects itself never.

`omit` is the definition of *on the page* as surely as the `where` is, so it is
part of the projection's version hash: a projection that starts omitting
rows cites differently, and its summary follows.

### `order by` and `limit`

`order by <binding> ascending|descending`, over anything bound except a moment.
Rows with no value for the sort key go last in either direction -- written as
a constant rank they would sort first descending and push real rows off a
limited page. **`limit` is refused without `order by`**: a limit with no order
returns an arbitrary subset that looks like a complete list and changes
between runs for reasons no reader can see. An order with no limit is fine;
that is just a sorted list.

Sort and limit are applied *after* any summary is computed, so a summary is
always about the whole population and never the page.

---

## `summarise` -- one row about the population

```
# The backlog, in one row.
summarise work_issue.backlog over work_issue.item:
    count items
    count items_stuck where stuck == 1
    total days_waiting in days = age_days where stuck == 1

    value:
        verdict =
            when items_stuck > 0 then "attention"
            otherwise "clear"

    flag backlog-stuck when items_stuck > 0:
        label "Stuck work"
        detail "{items_stuck} {items_stuck|item is:items are} sat still."
        severity attention
```

A separate declaration rather than a block inside `projection`, because a
projection answers "one row per record" and this answers "one row about the
population" -- two definitions, two names, two versions. Folding them would
give one name two answers, which is exactly what `name@version` exists to
prevent.

It aggregates **all** of one projection's rows, never the page: sort and
limit belong to the page, and a summary of the first three hundred rows under
a heading naming the whole population is a wrong number that reads as a right
one. It cannot read a record, a fact or a figure directly -- everything
arrives through the projection, so there is one population and one route to
it -- and it cannot summarise another summary, for the reason a reading may
not read a reading.

- **`count <name> [where <condition>]`** -- how many rows. Absent `where`
  means every row. **An unknown does not count, so a count is a floor**: a
  row the engine has not measured is not evidence that the thing being
  counted is true.
- **`total <name> in <unit> = <column> [where <condition>]`** -- a row value
  added up. Only a number may be summed -- a word would concatenate and a
  date is not in the numeric namespace at all. **An absent contribution makes
  the whole total absent** -- deliberately the opposite decision to a count,
  and stated in both places: a sum that skipped the unmeasured rows is
  arithmetic over a population nobody chose; it reads low, plausibly, and
  repairs itself later, which is the sawtooth signature. Rows a `where`
  excludes contribute nothing and are not absences. The unit is required
  rather than inherited from the column, because a share per row totals to a
  *quantity of shares*, which is not a share of anything.
- **`value:`** -- ladders and arithmetic over the counts and totals above,
  and over nothing else. A summary value may not read a row value: a row
  value is one number per record and the summary holds hundreds of them.
- **`flag`** -- exactly as in a projection, over the summary's own bindings.
- A count or total may not reuse a name the projection already binds -- one
  word would mean one row in one line and the whole population in the next.
- A `where` over a row value the projection does not bind is refused. A
  comparison that cannot be decided for a row -- an unknown, or an ordered
  test over something with no order -- does not put that row in the count,
  which is the floor rule again rather than a guess.

The summary hashes its projection's **version**, so renaming what a row value
means moves every count that reads it.

---

## `bundle` -- what travels together

```
# Everything the person card shows.
bundle team_person.card:
    merge_pace = reading team_person.to_merge over 7, 14, 30
    wip        = figure team_person.wip
    items      = projection work_issue.item
    backlog    = summarise work_issue.backlog
```

The composition stratum. The six declarations above answer *how is this
computed*; a bundle answers *what travels together* -- a precalculated
dashboard tile, requestable by name on the results surface as one request.
The response is the members' ordinary answers, in the written order (order is
substantive: a screen binds to positions the definition wrote), each carrying
its own version and provenance exactly as it would served alone.

**A bundle defines no calculation.** Members are names plus arguments,
nothing else -- no `select`, no unit, no band, no
cross-member arithmetic of any kind. A number derived from two members is a
rollup figure's job; a trend inside one window is the reading's own
`delta`. Serving a bundle *triggers* evaluation of its
members, and every rule that makes a number trustworthy stays in the member's
own definition and hash.

### The members

Each line binds a **slot** -- the address a client reads that member at --
to a declaration keyword, a name, and (for a windowed reading alone) an
optional window list. The binding is required on every member: a client
addresses `card.merge_pace`, so the tile's layout is decoupled from
definition names and a renamed reading is a one-line change to the tile
rather than a change to every screen. A slot is a bare word, unique within
its bundle, and an *address only* -- each member's answer keeps its own
definition's label and doc, because nothing may let a bundle rename what a
number is called. Two slots may name the same member when their window
lists differ (this month beside last month is two questions about one
reading); the same member over the same window list is refused as two
names for one answer. The list, in its order -- window order is
substantive, a screen may bind to positions -- so `over 30, 60` and
`over 60, 30` are two differently-shaped answers and both may exist.

- **`<slot> = reading <name> [over 7, 14, 30]`** -- the bucket spans to
  serve the reading over, unwritten meaning the serving default. A span is
  integer positions in the source figure's own sequence, counted back from
  the anchor, bucket 1 being the bucket the request is anchored in:
  `over 30` is the trailing thirty buckets, `over 1-30, 31-60` two exact,
  non-overlapping windows, and `over each 1-12` a window per bucket --
  twelve one-bucket windows, in order, exactly the sugar the HTTP
  parameter's `each:1-12` is. **No units ride on the spans** (`in hours`
  shipped briefly and was retired): what a bucket is lives in the figure's
  `group by`, hashed, so a tile serving a month figure walks months
  because the *figure* says so, never because the tile does. The same
  ceilings the request doors apply are applied here, at compile time, so a
  tile cannot commit to a request the server would refuse on every load: a
  span covers at most 3660 buckets and reaches at most 3660 days back
  through the figure's own rule (121 positions is six days of hours and
  thirty years of quarters), and one member asks for at most 366 windows --
  `over each 1-3660` is inside the span ceiling and is still 3,660 answers
  per subject. Only a *windowed* reading
  may carry the list; a live one is named bare, mirroring the language's
  rule that the argument list and the source form encode liveness twice,
  loudly -- written `over 7` a live member would accept a window, ignore
  it, and answer today under a heading saying seven days. A duplicate span
  is refused as the typo it is -- compared canonically, so `over 30, 1-30`
  is the same question twice, and an `each` expansion collides with the
  enumerated windows it stands for. (Honesty note: a bare live member
  compiles, and until live readings are servable a tile naming one answers
  the same not-yet refusal the reading's own route gives -- whole, never
  one member short.)
- **`<slot> = figure <name>`** -- its current value per subject. The same two shapes
  the bulk results surface declines to push are refused here at compile
  time: a **time-keyed** figure member would drag every stored bucket of
  every subject along on every request (declare a reading over it and name
  that), and a figure **split across** a dimension serves pairs, not
  subjects (name the rollup that adds its parts up).
- **`<slot> = projection <name>`** -- the page: rows, with the projection's own sort
  and limit, and its summary attached as always.
- **`<slot> = summarise <name>`** -- **the population row alone, without the
  projection's rows.** This is the serving capability the bundle adds: the
  row payload stays home, but the summary is still computed over ALL the
  projection's rows, never the page -- a summary of a page is a wrong number
  that reads right. There is deliberately no `with rows` modifier: a
  projection member means rows, a summarise member means the one row, and a
  tile wanting both names both -- in which case the projection is evaluated
  once and both members are served from it, so the two cannot disagree.

Every member must resolve to an existing declaration of its keyword's kind --
a name that is really something else is refused by what it actually is,
because `figure work_issue.item` compiling as "whatever that is" would make
what travels a surprise. A slot bound twice is refused, and so is the same
member under the same windows -- two names for one answer -- while two slots
over one reading with different spans are two questions and welcome. And
**a bundle may not name another bundle**: composition
stays flat -- one level of bundles over the declarations that compute -- so
there is no nesting to walk and no cycle to refuse.

Members are served at **one instant**: the clock is read once per bundle
request and handed to every member that takes one, extending the projection's
one-instant rule to the tile -- a page beside a headline evaluated at two
different moments can disagree with itself.

### A hash that cites nothing

A bundle is versioned like every other declaration -- so a changed tile shows
as a moved hash in the committed library artifact, which is the review
surface -- but the hash exists for that surface *only*: it appears in **no
storage key and no number's citation**. Nothing on screen ever cites the
bundle; every number inside cites its own member's `name@version`.

What is hashed is the member list -- slots, kinds, names and window
arguments, in written order (slots are structural: clients couple to them
as addresses, so a renamed slot is a changed tile; window arguments hash as
canonical spans, so `over 30`, `over 1-30` and `over 30 in days` are one
question with one hash). Prose stays out, like everywhere else. Member
*versions* stay
out too, deliberately -- the same asymmetry a windowed reading has with its
source figure: a member redefined underneath shows as that member's own moved
hash, on the artifact and on the wire, while the tile's composition -- which
did not change -- keeps its version.

---

## No settings

A definition never contains a tenant's numbers. Where a number varies it is a
**fact** -- a figure computed from the records that set it. Where it does not,
it is written in the definition, visible to the reader and hashed into the
version.

**Nothing reads a dial, and there is nowhere left to set one.** The lists a
schema declares are accepted and dropped, so a host need not empty them to
deploy; `PUT /tenants/{t}/settings` is gone. Each list held one kind of
number, and each of those is a fact now:

| List | Held | Reads it now |
|---|---|---|
| `figure_settings` | the numbers a calculation compared against | a figure named outright, or a literal |
| `reading_settings` | a band's threshold | a figure named in the ladder, or a literal |
| `project_settings` | a row value's or a flag's threshold | a figure bound with `read:`, or a literal |
| `bucket_settings` | a calendar, and an age filter's threshold | a field on the subject's record; a field on the owner's, or a number of days |

A dial named from any of those positions is refused, with the rewrite in the
message.

No path is reserved any more. `tenant.hoursPerDay` was the last one: the
renderer divided an effort by it to print "1d" instead of "8h", which made
the length of a working day something a tenant set from a form and every
effort on every board move when they did. An effort renders in hours, which
needs nothing from anybody.

---

## Versions

A definition's version **is** the hash of its semantics -- the first twelve
hex characters of a SHA-256 over a canonical JSON form of the compiled plan
-- and it is part of the storage key. That is what makes a definition change
a cache miss rather than an invalidation: the new version has no values, so
recomputing is a fresh write, and the old version's values stay intact to
explain any history that cites them. It is also the review surface: a host
that commits its compiled library sees every meaningful change as a moved
version in the diff.

Two properties, both held by construction and by test:

- **Prose does not change the hash.** Explanations, display templates and
  filter labels are all out: rewording an explanation never forks a version
  and never recomputes a stored value.
- **Neither does anything incidental.** Keys are sorted at every depth, line
  numbers are excluded, and absent optional parts are dropped -- so a
  refactor that builds the same plan in a different order, and a new optional
  keyword nobody uses, both leave every existing version where it was.
  Absent-unless-declared holds at every depth, which is what let bands be
  added to figures without rebuilding a single board.

What *is* hashed, and why each one had to be:

| In the hash | Because |
|---|---|
| the kind it reads, its `where` and its `group by`, with every filter it names spelled out | changing what `code_change.open` *means* changes what the figure counts, though the figure's own text is untouched |
| what each number is taken of, and its unit | the same integer reading "5d" or "5" is a scale change |
| the calculation, ladders and all | it is the number |
| a figure's `band:` ladder, thresholds and all | the band is one of the answers the figure gives -- and it costs nothing to move, since no value is stored under it. A named figure hashes as a figure, distinctly from a subject-field read of the same spelling, so the two can never be swapped under a version claiming nothing moved |
| a rollup's **source version** | redefine the parts and the total must rebuild, or it reads a number derived from a definition that no longer exists |
| a reading's statistics and `requires` floor, written or defaulted | a floor applied at read time would let two engines render one version differently |
| a reading's band ladder and its `on` (unless the default mean) | the band is the verdict, and a reading that starts wording it differently is a different definition |
| a projection's fields, joins, reads (including whether a read is `band of`), values, order and limit | a join decides *which record* a path is read off; `band of X` and `X` are different columns off one figure |
| a projection's flag templates | a flag's sentence is the whole content of that row |
| a summary's counts, totals, values, flags and its **projection's version** | rename what a row value means and every count moves |
| a bundle's member list -- kinds, names and window arguments, in written order | the response preserves that order, so a re-ordered tile is a different tile. Member *versions* are out (a moved member is its own moved hash, on the artifact and on the wire), and the bundle's hash is review-only: it appears in no storage key and no number's citation |

What deliberately is not: explanations, `display` templates, filter labels,
`keyed as` (it decides what the checker permits, not what the arithmetic
produces), declaration positions, and the schema itself -- a version is the
hash of a definition's semantics, and the same definition under two hosts is
the same definition. A `fact` declaration is the same case as `keyed as`,
one construct up: it has a version of its own (fields and shapes; prose and
the name/url pointers are out), but **no downstream version reads it** --
declaring facts over a previously schema-taught world moves nothing and
rebuilds nothing.

One asymmetry worth knowing: a **windowed reading hashes its source figure's
name, not its version**. A reading is not stored, so which figure version it
read is a fact about the evaluation and travels on the response -- a reading
citing a moved figure is visible rather than silently re-versioned. A *live*
reading is the exception: it has no source on the wire, so its own version is
the only provenance token there is, and it hashes everything it reads.

---

## The checker

The parser rejects only what it cannot represent; every rule that needs to
name a rule lives in the checker, which runs at compile time -- a definition
that does not compile is a build failure (or a 422 from
[`PUT /definitions`](http-api.md)), never a blank tile in front of a reader.
Every refusal says what to write instead or, wherever it can, what the mistake
would have *done*, because a message that only says "invalid" sends somebody
looking for a typo.

The ones most worth recognising, in the checker's own words. **Writing a
figure:**

- *"...has no `group by`, so nothing says which ... records are whose."* -- one
  number for everybody would move whenever any record did.
- *"...groups by time first. Name whose record it is and then when..."*
- *"...is split by ..., and nothing says what kind of record that names."* --
  write `connection_id as data_connection`.
- *"...is neither a field of ... nor a filter over it."* -- a word in a `where`
  that is nothing, answered with the filters there are.
- *"Leave out ...: this reads ..."* -- a field written with its own kind in
  front.
- *"...keeps some records by a condition on another kind..."* -- the keys never
  match, so it would read nought for everybody. `keyed as` is the fix when the
  sharing is real.
- *"`count(*)` counts the records. To count only some of them, say which in the
  `where`; for a share, divide one figure by another."*
- *"a figure reads one kind of record. To reach another, name a figure over
  that kind in the `select`, or follow a field..."* -- in place of a join.
- *"There are no subqueries. Make the inner part a figure of its own and name it
  in the `select`."*
- *"A query here has a name, so its answer can be kept up to date and used by
  others."* -- a bare `select`, with the line to put above it.
- *"...reads figures that are not grouped alike..."* / *"...is kept by ... and
  reads ..., which is kept by ..."* -- there is no one value of each to put side
  by side.
- *"...which has only one value per ..., so there is nothing to add."* -- adding
  up a figure that is not split.
- *"...takes a name that ... already has as a field."* -- one spelling would
  answer two things.
- *"...which is not a figure declared before it."* -- ordering, and the guard
  against circles.
- *"...produces a number nothing can name."* and *"...what it selects already
  says what the number is. Leave the unit out."*
- *"...adds up ..., a length of time. Waits added together are not a quantity
  anybody asked for..."*
- *"...takes the ... over everything ever collected, so it drifts as records pile
  up..."* -- a mean or a median needs a time in the `group by`.
- *"...measures days from ... to ..., which reads the clock."* -- a stored value
  may not.
- *"...returns a number from its when ladder."* -- a figure's ladder answers
  words.
- *"a "when" ladder must end in "otherwise"."*
- *"...has no explanation. Write `#` comment lines directly above the
  declaration..."*

**Bands:**

- *"...band compares against ..., which is not a figure declared before it."* (a
  reading says *"which is not a figure"*) -- a threshold outside the facts is
  the one number on a card nothing can cite.
- *"...and its band compares against ..., which answers a ..."* -- both are
  numbers by the time the ladder sees them, so the comparison runs and is wrong
  by whatever the units differ by.
- *"...which is stored in seconds, and its band compares against ... with no
  scale."* -- and the message does the division, because nobody reads 561600 as
  six and a half days.
- *"...answers a ... and cannot be banded."* -- there is nothing to compare.

**Readings:**

- *"...is not kept by time, so there is no window of it to summarise."*
- *"...summarises stored values, so it must declare (range)"* / *"...measures
  records as they stand now, so there is no window to ask for."* -- the
  difference is written twice on purpose.
- *"...summarises the values its figure stored, one for each stretch of time that
  figure is kept by, and a reading cannot cut them again."* -- a coarser view is
  a figure.
- *"the figure under ... stores a count, so ..."* -- a mean of daily counts is a
  mean per day wearing a label that says per record.
- *"...calculates both a sum and a distribution."* -- two numbers a reader can
  divide produce a third no definition claims.
- *"...takes a series over a figure keyed by the minute..."* / *"...takes a delta
  over a figure keyed by ..."* -- the points would be the records themselves.
- *"...which is one cell per bucket rather than one number."* -- a band over a
  `series` or a `delta`.
- *"...is a reading, and a reading may only read a figure."* -- no means of
  means.

**Projections, summaries and bundles:**

- *"...keeps rows by age: ..."* -- with `omit` in its place.
- *"...has a row for each ..., so it reads ..."* -- a page over another kind.
- *"...A request names whose page it is and which period, so write exactly those
  two..."* -- `scoped by`.
- *"...which is one value per ... Every row would be looked up..."* -- a figure
  about a different kind from the row.
- *"...reads the band of ..., which declares no band."*
- *"...rows and does not say in what order."* -- `limit` needs `order by`.
- *"flag ... interpolates ..., which nothing here binds."* -- it would print the
  word undefined in front of a reader.
- *"summary ... binds ..., which is already a value of ..."*
- *"...A member is written under its own keyword..."*
- *"a bundle may not name another bundle."*

---

## Deliberately absent

Each of these was considered and refused, and the refusals are as much a part
of the language as the grammar. The first group is what somebody who knows SQL
will reach for. Most of them would leave the engine unable to say which values a
changed record moves, or able to only by recalculating everybody's.

| Not here | Why, and what to write |
|---|---|
| joins | a changed record on either side would have to be traced through every pairing. `through` finds an owner; a figure over the other kind brings its number |
| subqueries | the inner part has no name, so nobody could look at it or cite it. Make it a figure |
| a `select` with no `group by` | any record moving would move the one number, for everyone reading it |
| anybody else's records | the same cost by another road: a share of a grand total moves for everybody when one record does. Show the total beside it, in a projection's [summary](#summarise----one-row-about-the-population) |
| a condition inside `count()` or `sum()` | one figure would have two populations. Two figures, divided |
| `having`, `limit`, `order by` on a figure | they choose among answers rather than work one out. A projection does |
| `distinct` | a record counts once already |
| comparing two fields in a `where` | the one comparison between fields is an age limit; for the rest, have the host send the answer as a field |
| `null` | a condition is met or it is not |
| `select *` | a figure is one number |

| Not here either | Why |
|---|---|
| `and` / `or` / `not` in a `when` ladder | a list of clauses is checkable; a boolean expression is a transliteration |
| minute counts other than 15 | how a figure is cut is a product decision; nothing has asked for them |
| a minute-resolution series | over a sparse figure the point *is* the record -- the raw collection the payload exists to withhold |
| aggregation in a projection | those are figures, and this engine claims one way to compute a number |
| a general `max(<field>)` over records | `latest` / `earliest` are the narrow case a definition wanted |
| arbitrary text | a figure that could return any string would be a template engine with a version hash |
| `key of <kind>` on a fact field | the correlation is said where it is used, in a `group by`; on the fact it would be declared twice |
| a unit on a fact field | a fact is structural, and what its number means is the figure's claim |
| a list of scalars in a fact | nothing can read one, and a field nothing can read is a construct nobody has checked |
| `work_hours` as a scale | doing it honestly is a working calendar, and doing it dishonestly is a dial wearing a keyword |
| more than 100 tests in a `where`, or text over 200 characters in one | each test is filed and kept up to date on its own; put a field on the record that says it |
| a figure reading a figure that keeps a `list` | a list is what a reading takes its median from, and there is no one number in it to read |
| "the month before" | an answer needing a period outside the one in view cannot be checked against the response that carries it; the change between neighbours is `delta`, where the range bounds it |
