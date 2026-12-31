// The notebook: write a definition, run it over the stored facts, and read how
// every answer was reached -- records first, answer last.
//
// The same bargain as the rest of the page: this file lays out what the
// server worked out. Counts, running totals, the sum with its numbers written
// in, and whether an answer moved all arrive rendered.

import { codeSurface, el, get, heldDraft, problem, send, stageDraft, tenant } from './app.js';

const KEPT = 'uratori.notebook.draft';

// Outlives the view, so a look at the Facts tab does not cost the run.
const held = {
  text: null, ran: null, tenant: null, run: null, info: null, of: null, subject: null, uses: [],
  window: null, scope: null, order: 'given', only: 'all', q: '',
  // Steps opened or shut by hand, so a re-run leaves them as they were.
  open: new Map(),
};

function remember(text) {
  held.text = text;
  try { localStorage.setItem(KEPT, text); } catch { /* a full or blocked store loses only the reload */ }
}

function recall() {
  if (held.text !== null) return held.text;
  try { return localStorage.getItem(KEPT) || ''; } catch { return ''; }
}

const few = (n, one, many) => `${n.toLocaleString('en')} ${n === 1 ? one : many || `${one}s`}`;

const KINDS = [
  ['figure', 'Figures'], ['reading', 'Readings'], ['projection', 'Projections'],
  ['summary', 'Summaries'], ['bundle', 'Bundles'], ['filter', 'Filters'],
];
// Steps that are the working itself, against those that only pick records.
const CALC = new Set(['read', 'figures', 'fields', 'work', 'check', 'band', 'carry']);

const STILL = matchMedia('(prefers-reduced-motion: reduce)');

const VERDICTS = {
  matched: 'yes', failed: 'no', unknown: 'can’t tell', 'not-reached': 'not needed',
};

export async function notebookView(params) {
  const source = await get('source');
  if (!source.ok) return [problem(source, 'There are no definitions to work with yet:')];
  if (!source.body.editable) {
    return [el('h1', {}, 'Notebook'), el('div', { class: 'notice' },
      'This deployment does not grant editing from the UI, and the notebook is part of it. ',
      'The operator can enable both with ', el('span', { class: 'mono' }, 'URATORI_UI_EDIT=on'), '.')];
  }

  const vocab = {
    kinds: source.body.kinds,
    names: new Map(source.body.declarations.map((d) => [d.name, d.kind])),
  };
  const taught = new Set(source.body.declarations.map((d) => d.name));
  const named = (kind) => source.body.declarations.filter((d) => d.kind === kind).map((d) => d.name);
  // Another tenant's answers must never sit under this one's name.
  const elsewhere = held.run !== null && held.tenant !== tenant();
  if (elsewhere) Object.assign(held, { run: null, info: null, subject: null, scope: null, q: '' });

  // ---- the page ----------------------------------------------------------
  const surface = codeSurface({
    text: recall(), vocab, label: 'the definition being written',
    onEdit: () => edited(), onRun: () => run(),
  });
  const runButton = el('button', { class: 'nb-run', onclick: () => run() }, 'Run');
  const picker = el('select', {
    class: 'nb-open', 'aria-label': 'open a definition', onchange: () => { open(picker.value); },
  }, el('option', { value: '' }, 'Open…'),
  KINDS.map(([kind, label]) => [label, named(kind)]).filter(([, names]) => names.length)
    .map(([label, names]) => el('optgroup', { label },
      names.map((name) => el('option', { value: name }, name)))));
  const fault = el('div', { 'aria-live': 'polite' });
  const uses = el('div', { class: 'nb-uses' });
  const movesBox = el('section', { class: 'nb-moves' });
  const reviewButton = el('button', { onclick: () => review() }, 'Review and save…');
  const stale = el('p', { class: 'nb-stale', hidden: '' });
  const results = el('div', { class: 'nb-results' });
  const answersBox = el('section', { class: 'nb-answers', 'aria-label': 'answers' });
  const stepsBox = el('section', { class: 'nb-work', 'aria-label': 'how the answer was worked out' });

  // Every request that repaints is numbered against its own kind: a slow
  // answer about an earlier choice must not land over a later one.
  const turn = { run: 0, answers: 0, steps: 0 };
  // Set by a run somebody asked for, so its steps play once; `settle` ends a
  // playing one with everything in place.
  let fresh = false;
  let settle = () => {};

  // Reaching for a step means the reader is done watching.
  stepsBox.addEventListener('click', (event) => {
    if (!event.target.closest('.nb-again')) settle();
  }, true);

  function edited() {
    settle();
    remember(surface.input.value);
    surface.setError(null);
    fault.replaceChildren();
    markStale();
  }

  function markStale() {
    const old = held.run !== null && surface.input.value !== held.ran;
    stale.hidden = !old;
    stale.textContent = 'The definition has changed since this run. Run it again to update the answers.';
    results.classList.toggle('old', old);
    movesBox.classList.toggle('old', old);
  }

  // ---- choosing what to work on -------------------------------------------
  async function open(name) {
    picker.value = '';
    if (!name) return;
    const found = await get(`notebook/open/${encodeURIComponent(name)}`);
    if (!found.ok) { fault.replaceChildren(problem(found, 'That could not be opened:')); return; }
    setText(found.body.draft);
    held.uses = found.body.uses;
    Object.assign(held, { of: null, subject: null, scope: null, window: null, order: 'given', q: '' });
    drawUses();
    run();
  }

  function setText(text) {
    // Through the native edit so that undo brings the previous draft back:
    // opening a figure replaces whatever was being written.
    surface.input.focus();
    surface.input.select();
    if (!document.execCommand('insertText', false, text)) surface.replace(text);
    surface.close();
    surface.goTo(1);
    edited();
  }

  function startNew() {
    const kind = (named('figure')[0] || 'subject.x').split('.')[0];
    setText([
      '# Say what this number means, in a sentence.',
      `figure ${kind}.my_figure:`,
      '    display "{value}"',
      '',
      '    select count(*)',
      '    from ',
      '    group by ',
      '',
    ].join('\n'));
    held.uses = [];
    drawUses();
    surface.goTo(6, 9);
  }

  function drawUses() {
    uses.replaceChildren(...(held.uses.length ? [
      el('p', { class: 'dim' }, 'Read from the library:'),
      el('ul', {}, held.uses.map((u) => el('li', {},
        el('button', {
          onclick: () => {
            held.uses = held.uses.filter((other) => other !== u);
            setText(`${u.source}\n\n${surface.input.value}`);
            drawUses();
          },
        }, 'Edit here'),
        el('code', { title: u.source }, u.source.split('\n').filter((l) => !l.startsWith('#'))[0])))),
    ] : []));
  }

  // ---- what recalculates it ------------------------------------------------
  function drawMoves() {
    const at = held.run === null ? null : target();
    movesBox.hidden = !at;
    if (!at) return;
    const { sources, feeds, everything } = at.moves;
    const name = (called, said = called) => (taught.has(called)
      ? el('a', { class: 'mono', title: called, href: `#/definitions/${encodeURIComponent(called)}` }, said)
      : el('code', { title: called }, said));
    // The kind in front is left off where it is this definition's own.
    const own = `${at.name.split('.')[0]}.`;
    const short = (called) => name(called, called.startsWith(own) ? called.slice(own.length) : called);
    // One row a field, however many of the figures underneath read it.
    const fields = new Map();
    for (const source of sources) {
      for (const f of source.fields) {
        const key = `${f.kind}.${f.field}`;
        if (!fields.has(key)) fields.set(key, { does: new Set(), by: [] });
        fields.get(key).does.add(f.does);
        fields.get(key).by.push(source.name);
      }
    }
    const kinds = [...new Set(sources.flatMap((s) => [...s.fields.map((f) => f.kind), ...s.arrivals]))];
    const clocks = [...new Set(sources.map((s) => s.clock).filter(Boolean))];
    const listed = (names) => names.flatMap((text, n) => [
      n === 0 ? '' : n === names.length - 1 ? ' or ' : ', ', el('code', {}, text)]);
    const below = sources.length > 1;
    const row = ([key, { does, by }]) => el('tr', {},
      el('td', {}, el('code', {}, key)), el('td', {}, [...does].join(', ')),
      below ? el('td', {}, by.flatMap((called, n) => [n ? ', ' : '', short(called)])) : null);
    movesBox.replaceChildren(
      el('h2', {}, 'What recalculates this'),
      el('table', {},
        below ? el('thead', {}, el('tr', {}, el('th', {}, 'Field'), el('th', {}, 'Decides'), el('th', {}, 'In'))) : null,
        el('tbody', {}, [...fields].map(row))),
      kinds.length ? el('p', {}, 'So does adding or removing a ', listed(kinds), '.') : '',
      el('p', {}, clocks.length ? clocks.join(' ') : 'Nothing else does, and time passing never does.'),
      ...(everything.length ? [el('p', { class: 'nb-dear' },
        'Any change to a ', listed(everything),
        ' recalculates every figure here, because other records are filed by it.')] : []),
      el('h2', {}, feeds.length ? `It recalculates ${few(feeds.length, 'more', 'more')}` : 'Nothing reads it'),
      feeds.length ? el('ul', {}, feeds.map((feed) => el('li', {}, name(feed.name),
        feed.through === at.name ? null : el('span', { class: 'dim' }, ' through ', el('code', {}, feed.through))))) : '');
  }

  // ---- running -------------------------------------------------------------
  // `text` is given when a run the server has let go of is being repeated: that
  // is a question about what was run, not about what has been typed since.
  async function run(again = null) {
    const text = again ?? surface.input.value;
    const mine = ++turn.run;
    settle();
    surface.close();
    if (!tenant()) {
      fault.replaceChildren(el('div', { class: 'notice' }, 'No tenant holds any facts yet, so there is nothing to run over.'));
      return;
    }
    runButton.disabled = true;
    runButton.textContent = 'Running…';
    const answer = await send('POST', `tenants/${encodeURIComponent(tenant())}/notebook`,
      { draft: text, previous: held.run });
    if (mine !== turn.run || !surface.shell.isConnected) return;
    runButton.disabled = false;
    runButton.textContent = 'Run';
    if (!answer.ok) { fault.replaceChildren(problem(answer, 'This did not run.')); return; }
    const ran = answer.body;
    if (!ran.ok) { showRefusal(ran.refusal); return; }
    fault.replaceChildren();
    surface.setError(null);
    fresh = again === null;
    held.run = ran.run;
    held.tenant = tenant();
    held.ran = text;
    held.uses = ran.uses;
    held.info = ran;
    // What is being written comes last; a tab already chosen stays.
    if (!ran.targets.some((t) => t.id === held.of)) {
      Object.assign(held, {
        of: ran.targets[ran.targets.length - 1].id,
        subject: null, scope: null, window: null, order: 'given', q: '',
      });
    }
    held.only = 'all';
    for (const t of ran.targets) vocab.names.set(t.name, t.kind);
    drawUses();
    markStale();
    await drawResults();
  }

  function showRefusal(refusal) {
    surface.setError(refusal.line);
    fault.replaceChildren(el('div', { class: 'notice problem', role: 'alert' },
      refusal.line == null ? null : el('a', {
        href: '#', onclick: (event) => { event.preventDefault(); surface.goTo(refusal.line); },
      }, `Line ${refusal.line}: `),
      refusal.elsewhere
        ? ['This change stops ', el('code', {}, refusal.elsewhere), ' from working: ']
        : null,
      refusal.message));
  }

  // ---- the answers ---------------------------------------------------------
  async function drawResults() {
    drawMoves();
    if (held.run === null) {
      results.replaceChildren(el('div', { class: 'nb-empty' },
        el('h2', { class: 'subject' }, 'Nothing has been run yet'),
        el('p', {}, 'Open a definition or write one, then press Run. Running saves nothing.')));
      return;
    }
    const info = held.info;
    results.replaceChildren(
      ...(info.targets.length > 1 ? [el('div', { class: 'nb-tabs' }, info.targets.map((t) =>
        el('button', {
          'aria-pressed': t.id === held.of ? 'true' : 'false', title: `${t.kind} ${t.name}`,
          onclick: () => {
            Object.assign(held, { of: t.id, subject: null, scope: null, window: null, only: 'all', q: '' });
            drawResults();
          },
        }, t.id)))] : []),
      answersBox, stepsBox);
    await drawAnswers();
  }

  const target = () => held.info.targets.find((t) => t.id === held.of);

  function asking(more) {
    const query = new URLSearchParams(more);
    if (held.window !== null) query.set('window', held.window);
    if (held.scope !== null) query.set('scope', held.scope);
    return query;
  }

  function windowBox(at) {
    const box = el('input', {
      class: 'nb-window', 'aria-label': 'window', value: held.window ?? (at.kind === 'reading' ? '30' : '1-1'),
      title: '30 is the last 30; 31-60 is the 30 before them',
      onchange: () => { held.window = box.value.trim() || null; drawAnswers(); },
    });
    return el('label', { class: 'faint' }, 'Window ', box);
  }

  let pause = 0;

  async function drawAnswers() {
    const mine = ++turn.answers;
    const answer = await get(`notebook/runs/${held.run}/answers?${asking({
      of: held.of, order: held.order, only: held.only, q: held.q,
    })}`);
    if (mine !== turn.answers || !answersBox.isConnected) return;
    if (answer.status === 410) { await run(held.ran); return; }
    if (answer.status === 422) {
      // The box stays, with what was typed still in it, to be put right.
      const typing = document.activeElement?.classList.contains('nb-window');
      const box = windowBox(target());
      settle();
      answersBox.replaceChildren(
        el('div', { class: 'nb-bar' }, box),
        el('div', { class: 'nb-refused' }, problem(answer, 'That window cannot be shown:')));
      stepsBox.replaceChildren();
      if (typing) box.querySelector('input').focus();
      return;
    }
    if (!answer.ok) { answersBox.replaceChildren(problem(answer, 'The answers could not be read:')); return; }
    const page = answer.body;
    const at = target();
    if (held.subject === null && page.answers.length) held.subject = page.answers[0].subject;

    const search = answersBox.querySelector('input[type="search"]') || el('input', {
      type: 'search', placeholder: 'Find', 'aria-label': 'find an answer',
      oninput: () => {
        held.q = search.value;
        clearTimeout(pause);
        pause = setTimeout(drawAnswers, 150);
      },
    });
    if (search.value !== held.q) search.value = held.q;
    // Everything here is rebuilt, so whoever was on a control is put back on it.
    const at_ = document.activeElement;
    const was = answersBox.contains(at_)
      ? at_.dataset.at ?? at_.getAttribute('aria-label')
      : null;
    const choice = (label, value, options, pick) => {
      const box = el('select', { 'aria-label': label, onchange: () => { pick(box.value); drawAnswers(); } },
        options.map(([v, text]) => el('option', { value: v, selected: v === value ? '' : undefined }, text)));
      return box;
    };
    const narrow = (value, label) => el('button', {
      'data-at': value,
      'aria-pressed': held.only === value ? 'true' : 'false',
      onclick: () => { held.only = held.only === value ? 'all' : value; drawAnswers(); },
    }, label);
    const single = page.columns.length === 1;
    const orders = [
      page.paged ? ['given', 'As the page sorts'] : null, ['name', 'By name'],
      ['high', single ? 'Highest first' : `Highest ${page.columns[0]}`],
      ['low', single ? 'Lowest first' : `Lowest ${page.columns[0]}`],
    ].filter(Boolean);

    let windows = null;
    if (at.windowed && at.windows.length) {
      windows = choice('window', held.window ?? at.windows[0], at.windows.map((w) => [w, `Window ${w}`]),
        (w) => { held.window = w; });
    } else if (at.windowed) {
      windows = windowBox(at);
    }

    const cell = (text) => text ?? el('span', { class: 'faint' }, '–');
    // The earlier answer sits under the cell it differs from, so a wide row
    // does not need three copies of its columns.
    const row = (a) => el('tr', {
      class: a.subject === held.subject ? 'chosen' : '', onclick: () => choose(a.subject),
    },
    el('td', {}, el('button', {
      class: 'nb-name', 'data-at': `row ${a.subject}`,
      'aria-pressed': a.subject === held.subject ? 'true' : 'false',
    }, a.name)),
    a.cells.map((text, n) => el('td', { class: 'num' }, cell(text),
      a.was !== null && a.was[n] !== text ? el('div', { class: 'nb-was' }, 'was ', cell(a.was[n])) : null,
      a.differs && a.live !== null && a.live[n] !== text
        ? el('div', { class: 'nb-was differs' }, 'board ', cell(a.live[n])) : null)),
    el('td', {}, a.level ? el('span', { class: 'nb-word' }, a.level) : null,
      a.was !== null && a.was_level !== a.level
        ? el('div', { class: 'nb-was' }, 'was ', cell(a.was_level)) : null,
      a.differs && a.live !== null && a.live_level !== a.level
        ? el('div', { class: 'nb-was differs' }, 'board ', cell(a.live_level)) : null,
      a.differs && a.live === null ? el('span', { class: 'nb-was differs' }, 'not on the board') : null));
    const words = page.answers.some((a) => a.level || (a.differs && a.live === null));

    // Filtered, because replaceChildren prints a null as the word.
    answersBox.replaceChildren(...[
      el('div', { class: 'nb-bar' },
        el('strong', {}, few(page.total, 'answer')),
        el('span', { class: 'faint' }, `${few(held.info.records, 'record')}, ${held.info.seconds} s`),
        el('span', { class: 'spacer' }), windows,
        page.scopes.length
          ? choice('subject', held.scope ?? page.scopes[0].subject, page.scopes.map((s) => [s.subject, s.name]),
            (v) => { held.scope = v; held.subject = null; })
          : null,
        page.total > 1 ? search : null,
        page.total > 1 ? choice('order', held.order === 'given' && !page.paged ? 'name' : held.order, orders,
          (v) => { held.order = v; }) : null),
      el('div', { class: 'nb-diffs' },
        page.moved ? narrow('moved', `${few(page.moved, 'answer')} changed since the last run`) : null,
        page.differing
          ? narrow('differing', `${few(page.differing, 'answer differs', 'answers differ')} from the board`)
          : el('span', { class: 'faint' }, page.compared ? 'Matches the board' : 'Nothing current on the board to compare with'),
        page.note ? el('span', { class: 'faint' }, page.note) : null),
      page.answers.length ? el('div', { class: 'nb-list' }, el('table', {},
        el('thead', {}, el('tr', {}, el('th', {}, 'Name'),
          page.columns.map((c) => el('th', { class: 'num' }, c)), el('th', {}, ''))),
        el('tbody', {}, page.answers.map(row)))) : null,
      page.answers.length < page.matching
        ? el('p', { class: 'faint' }, `First ${page.answers.length} of ${page.matching.toLocaleString('en')}`)
        : null,
      page.matching === 0 ? el('p', { class: 'dim' }, 'No answer matches.') : null,
    ].filter((node) => node !== null));
    answersBox.classList.toggle('worded', words);
    const chosen = answersBox.querySelector('tr.chosen');
    if (chosen) {
      // The list scrolls inside itself; scrollIntoView would move the page too.
      const list = answersBox.querySelector('.nb-list');
      list.scrollTop = chosen.offsetTop - list.clientHeight / 2;
    }
    if (was) {
      const back = [...answersBox.querySelectorAll('[aria-label], [data-at]')]
          .find((node) => (node.dataset.at ?? node.getAttribute('aria-label')) === was);
      back?.focus({ preventScroll: true });
    }
    await drawSteps();
  }

  function choose(subject) {
    held.subject = subject;
    for (const row of answersBox.querySelectorAll('tbody tr')) row.classList.remove('chosen');
    drawAnswers();
  }

  // ---- the steps -------------------------------------------------------------
  async function drawSteps() {
    const mine = ++turn.steps;
    if (held.subject === null) { settle(); stepsBox.replaceChildren(); return; }
    const answer = await get(`notebook/runs/${held.run}/steps?${asking({ of: held.of, subject: held.subject })}`);
    if (mine !== turn.steps || !stepsBox.isConnected) return;
    if (answer.status === 410) { await run(held.ran); return; }
    const playing = fresh;
    fresh = false;
    settle();
    if (answer.status === 404) {
      stepsBox.replaceChildren(el('p', { class: 'dim' }, 'No answer here for the one you were looking at.'));
      return;
    }
    if (!answer.ok) { stepsBox.replaceChildren(problem(answer, 'The steps could not be read:')); return; }
    const found = answer.body;
    const again = el('button', { class: 'nb-again', onclick: () => {
      if (stepsBox.classList.contains('playing')) settle(); else play(found, again);
    } }, 'Replay');
    stepsBox.replaceChildren(...[
      el('h2', { class: 'nb-how' }, found.subject_name,
        found.result !== null ? el('strong', {}, found.result) : null,
        found.level ? el('span', { class: 'nb-word' }, found.level) : null,
        el('span', { class: 'spacer' }), STILL.matches ? null : again),
      found.agrees === false
        ? el('p', { class: 'nb-warn' }, 'These steps do not add up to the answer in the table. Trust neither until that is explained.')
        : null,
      ...workings(found),
    ].filter((node) => node !== null));
    if (playing && !STILL.matches) play(found, again);
  }

  // Plays the steps back in order: a count falls to what was kept, and a
  // calculation goes through its records with the server's own running total.
  // It is the finished work shown again, not progress -- a run is over in less
  // time than this takes -- and whatever stops it leaves the real page.
  function play(found, button) {
    const steps = found.sections.flatMap((section) => section.steps);
    const items = [...stepsBox.querySelectorAll(':scope > .nb-section > .nb-steps > .nb-step')];
    const acts = items.map((item, n) => {
      const step = steps[n];
      const out = item.querySelector(':scope > .nb-out strong');
      const rows = [...item.querySelectorAll(':scope > .nb-body:not([hidden]) > .nb-ledger tbody tr')];
      const falls = step.before !== null && step.after !== null && step.before !== step.after;
      return {
        item, step, out, rows, falls, final: out ? out.textContent : null,
        takes: CALC.has(step.kind) && rows.length > 1 ? Math.min(300 + rows.length * 25, 1100) : falls ? 420 : 240,
      };
    });
    // However many steps there are, nobody waits long for them.
    const speed = Math.max(1, acts.reduce((sum, act) => sum + act.takes, 0) / 5000);
    let at = 0;
    let began = null;
    let frame = 0;

    const finish = () => {
      settle = () => {};
      cancelAnimationFrame(frame);
      stepsBox.classList.remove('playing');
      for (const act of acts) {
        act.item.classList.remove('done', 'now');
        act.item.style.removeProperty('--kept');
        for (const row of act.rows) row.classList.remove('ahead');
        if (act.out) act.out.textContent = act.final;
      }
      surface.mark(null);
      button.textContent = 'Replay';
    };
    const show = (act, part) => {
      if (act.falls && act.out) {
        const count = Math.round(act.step.before + (act.step.after - act.step.before) * part);
        act.out.textContent = count.toLocaleString('en');
        act.item.style.setProperty('--kept', String(count / Math.max(act.step.before, act.step.after)));
        return;
      }
      if (!act.rows.length) return;
      const upto = Math.max(1, Math.ceil(act.rows.length * part));
      act.rows.forEach((row, n) => row.classList.toggle('ahead', n >= upto));
      const scroll = act.rows[0].closest('.nb-scroll');
      const last = act.rows[upto - 1];
      scroll.scrollTop = last.offsetTop + last.offsetHeight - scroll.clientHeight;
      const total = act.step.running ? act.step.kept?.rows[upto - 1]?.running : null;
      if (act.out && total) act.out.textContent = total;
    };
    const tick = (now) => {
      if (!stepsBox.isConnected) { finish(); return; }
      const act = acts[at];
      if (began === null) {
        began = now;
        act.item.classList.add('now');
        surface.mark(act.step.line);
      }
      const part = Math.min(1, (now - began) * speed / act.takes);
      show(act, part);
      if (part === 1) {
        if (act.out) act.out.textContent = act.final;
        act.item.classList.replace('now', 'done');
        at += 1;
        began = null;
      }
      if (at === acts.length) finish(); else frame = requestAnimationFrame(tick);
    };

    settle();
    if (!acts.length) return;
    settle = finish;
    button.textContent = 'Skip';
    stepsBox.classList.add('playing');
    frame = requestAnimationFrame(tick);
  }

  function workings(found) {
    const alone = found.sections.length === 1;
    let number = 0;
    const above = new Set(found.sections.map((s) => s.figure));
    return found.sections.map((section) => el('div', { class: 'nb-section' },
      alone ? null : el('h3', { title: section.doc },
        el('code', {}, section.figure), el('strong', {}, section.result ?? 'no answer')),
      el('ol', { class: 'nb-steps' }, section.steps.map((step) => {
        number += 1;
        return stepItem(step, number, above, section.figure);
      }))));
  }

  function stepItem(step, number, above, owner) {
    const point = (on) => surface.mark(on ? step.line : null);
    const narrows = step.after !== null && (step.before !== null || step.kind === 'choose');
    const parts = body(step, above);
    const key = `${owner} ${step.code}`;
    const shown = parts.length > 0 && (held.open.get(key) ?? CALC.has(step.kind));
    const box = el('div', { class: 'nb-body', hidden: shown ? undefined : '' });
    // Built on first opening: a step can hold two hundred rows a side.
    let built = false;
    const build = () => { if (!built) { built = true; box.append(...parts.flatMap((part) => part())); } };
    if (shown) build();
    const toggles = [];
    const toggle = () => {
      build();
      box.hidden = !box.hidden;
      held.open.set(key, !box.hidden);
      for (const button of toggles) button.setAttribute('aria-expanded', String(!box.hidden));
    };
    const pressable = (cls, label, ...inside) => {
      if (!parts.length) return el('span', { class: cls }, ...inside);
      const button = el('button', {
        class: cls, 'aria-expanded': String(shown), 'aria-label': label, onclick: toggle,
      }, ...inside);
      toggles.push(button);
      return button;
    };
    const code = step.code;
    const said = step.worked ?? step.rule;
    return el('li', {
      // A step that let everything through is quieter than one that decided something.
      class: `nb-step ${step.kind}${CALC.has(step.kind) ? ' calc' : ''}${narrows && step.before === step.after ? ' same' : ''}`,
      onmouseenter: () => point(true), onmouseleave: () => point(false),
    },
    pressable('nb-n', `step ${number}`, String(number)),
    step.line !== null
      ? el('button', { class: 'nb-code', title: `Line ${step.line}`, onclick: () => surface.goTo(step.line) }, code)
      : el('span', { class: 'nb-code' }, code),
    el('div', { class: 'nb-vals' },
      said ? el('span', {}, said) : null,
      step.worked !== null && step.rule !== null ? el('span', { class: 'nb-note' }, step.rule) : null),
    narrows
      ? pressable('nb-out', null, ...(step.before === null ? [] : [
        el('span', { class: 'faint' }, `${step.before.toLocaleString('en')} → `)]),
      el('strong', {}, step.after.toLocaleString('en')))
      : step.result !== null || step.kind === 'read'
        ? pressable('nb-out', null, el('strong', {}, step.result ?? 'no answer')) : null,
    step.warnings.map((text) => el('p', { class: 'nb-warn' }, text)),
    box);
  }

  // What opens under a step, as builders, so a shut one costs nothing.
  function body(step, above) {
    const out = [];
    if (step.checks.length) out.push(() => [checks(step)]);
    if (step.left_out && step.left_out.total) {
      out.push(() => [
        el('p', { class: 'nb-side' }, `${few(step.left_out.total, 'record')} ${step.unfiled ? 'in no group' : 'out'}`),
        ledger(step, step.left_out, 'out')]);
    }
    // A single value whose own workings sit just above needs no table here.
    const said = step.kind === 'figures' && step.kept && step.kept.total === 1 && step.columns.length === 0
      && above.has(step.kept.rows[0].figure);
    if (step.kept && step.kept.total && !said) {
      out.push(() => [
        CALC.has(step.kind) ? null
          : el('p', { class: 'nb-side' }, `${few(step.kept.total, 'record')} ${step.kind === 'add' ? 'added' : 'in'}`),
        ledger(step, step.kept, '')].filter((node) => node !== null));
    }
    return out;
  }

  function checks(step) {
    return el('table', { class: 'nb-checks' }, el('tbody', {}, step.checks.map((check) =>
      el('tr', { class: check.verdict },
        el('td', {}, el('code', {}, check.text)),
        el('td', { class: 'mono' }, check.worked ?? ''),
        el('td', {}, VERDICTS[check.verdict])))));
  }

  function ledger(step, listing, tone) {
    const reads = tone !== 'out' && CALC.has(step.kind);
    const hasValue = reads && step.value_column !== null;
    const running = reads && step.running;
    const width = 1 + step.columns.length + (hasValue ? 1 : 0) + (running ? 1 : 0);
    const blank = () => el('span', { class: 'nb-unset' }, 'not set');
    const row = (r) => {
      const line = el('tr', { class: r.picked ? 'picked' : '' },
        el('td', {}, r.figure
          ? el('button', { class: 'nb-name', onclick: () => nested(line, r, width) }, r.title ?? r.key)
          : step.record_kind && step.kind !== 'fields'
            ? el('a', { href: `#/facts/${encodeURIComponent(step.record_kind)}/${encodeURIComponent(r.key)}` }, r.title ?? r.key)
            : (r.title ?? r.key)),
        r.cells.map((text) => el('td', { class: 'mono' }, text === null ? blank() : text === '' ? '""' : text)),
        hasValue ? el('td', { class: 'num mono' }, r.value ?? blank()) : null,
        running ? el('td', { class: 'num mono dim' }, r.running ?? '') : null);
      return line;
    };
    // Two short columns need no heading; a tested field or a total does.
    const headed = step.columns.length > 0 || running;
    return el('div', { class: `nb-ledger ${tone}` },
      el('div', { class: 'nb-scroll' }, el('table', {},
        headed ? el('thead', {}, el('tr', {},
          el('th', {}, ''),
          step.columns.map((c) => el('th', {}, c)),
          hasValue ? el('th', { class: 'num' }, step.value_column) : null,
          running ? el('th', { class: 'num' }, 'running') : null)) : null,
        el('tbody', {}, listing.rows.map(row)))),
      listing.rows.length < listing.total
        ? el('p', { class: 'faint' }, `First ${listing.rows.length} of ${listing.total.toLocaleString('en')} listed; all are counted.`)
        : null);
  }

  async function nested(line, r, width) {
    // A part worked out by another definition opens under its own row.
    if (line.nextSibling && line.nextSibling.classList.contains('nb-nested')) {
      line.nextSibling.remove();
      return;
    }
    const cell = el('td', { colspan: String(width) }, el('p', { class: 'faint' }, 'Loading…'));
    line.after(el('tr', { class: 'nb-nested' }, cell));
    const answer = await get(`notebook/runs/${held.run}/steps?${asking({
      of: r.figure, subject: r.subject, kind: r.of,
    })}`);
    cell.replaceChildren(...(answer.ok
      ? workings(answer.body)
      : [problem(answer, 'The steps could not be read:')]));
  }

  // ---- saving ------------------------------------------------------------------
  async function review() {
    const draftText = surface.input.value;
    const merged = await send('POST', 'notebook/merge', { draft: draftText });
    if (!merged.ok) { fault.replaceChildren(problem(merged, 'This could not be prepared:')); return; }
    if (!merged.body.ok) { showRefusal(merged.body.refusal); return; }
    const hand = () => {
      stageDraft(merged.body.fingerprint, merged.body.source);
      location.hash = '#/edit';
    };
    const waiting = heldDraft();
    if (waiting === null || waiting === merged.body.source) { hand(); return; }
    fault.replaceChildren(el('div', { class: 'notice problem', role: 'alert' },
      'The Editor holds changes you have not saved. ',
      el('button', { onclick: () => { location.hash = '#/edit'; } }, 'Go to them'), ' ',
      el('button', { onclick: hand }, 'Replace them with this')));
  }

  drawUses();
  markStale();
  const asked = params.get('open');
  if (asked) {
    history.replaceState(null, '', '#/notebook'); // a reload must not reopen it over later edits
    setTimeout(() => open(asked), 0);
  } else {
    setTimeout(() => (elsewhere ? run() : drawResults()), 0);
  }

  return [el('div', { class: 'nb' },
    el('div', { class: 'nb-write' },
      el('div', { class: 'nb-bar' }, picker,
        el('button', { onclick: startNew }, 'New figure'),
        el('span', { class: 'spacer' }),
        el('span', { class: 'faint nb-key' }, navigator.platform.startsWith('Mac') ? '⌘ Enter' : 'Ctrl Enter'),
        runButton),
      surface.shell, fault, movesBox, uses,
      el('div', { class: 'nb-bar' }, reviewButton,
        el('span', { class: 'faint' }, 'Nothing is saved until you save it in the Editor.'))),
    el('div', { class: 'nb-read' }, stale, results))];
}
