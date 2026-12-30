// The notebook: write a figure, run it over the stored facts, and read how
// every answer was reached -- records first, answer last.
//
// The same bargain as the rest of the page: this file lays out what the
// server worked out. Counts, running totals, the sum with its numbers written
// in, and whether an answer moved all arrive rendered.

import { codeSurface, el, get, problem, send, stageDraft, tenant } from './app.js';

const KEPT = 'uratori.notebook.draft';
const FIRST_ROWS = 8;

// Outlives the view, so a look at the Facts tab does not cost the run.
const held = {
  text: null, ran: null, run: null, figure: null, subject: null, uses: [],
  order: 'name', only: 'all', q: '',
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
  const figures = source.body.declarations.filter((d) => d.kind === 'figure').map((d) => d.name);

  // ---- the page ----------------------------------------------------------
  const surface = codeSurface({
    text: recall(), vocab, label: 'the figure being written',
    onEdit: () => edited(), onRun: () => run(),
  });
  const runButton = el('button', { class: 'nb-run', onclick: () => run() }, 'Run');
  const picker = el('select', {
    class: 'nb-open', 'aria-label': 'open a figure', onchange: () => { openFigure(picker.value); },
  }, el('option', { value: '' }, 'Open a figure…'),
  figures.map((name) => el('option', { value: name }, name)));
  const fault = el('div', { 'aria-live': 'polite' });
  const uses = el('div', { class: 'nb-uses' });
  const reviewButton = el('button', { onclick: () => review() }, 'Review and save…');
  const stale = el('p', { class: 'nb-stale', hidden: '' });
  const results = el('div', { class: 'nb-results' });
  const answersBox = el('section', { class: 'nb-answers', 'aria-label': 'answers' });
  const stepsBox = el('section', { class: 'nb-work', 'aria-label': 'how the answer was worked out' });

  // Every request that repaints is numbered against its own kind: a slow
  // answer about an earlier choice must not land over a later one.
  const turn = { run: 0, answers: 0, steps: 0 };

  function edited() {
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
  }

  // ---- choosing what to work on -------------------------------------------
  async function openFigure(name) {
    picker.value = '';
    if (!name) return;
    const found = await get(`notebook/open/${encodeURIComponent(name)}`);
    if (!found.ok) { fault.replaceChildren(problem(found, 'That figure could not be opened:')); return; }
    setText(found.body.draft);
    held.uses = found.body.uses;
    held.subject = null;
    held.q = '';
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
    const kind = (figures[0] || 'subject.x').split('.')[0];
    setText([
      '# Say what this number means, in a sentence.',
      `figure ${kind}.my_figure:`,
      '    display "{value}"',
      '',
      '    depends:',
      '        mine = ',
      '',
      '    calculate:',
      '        count(mine)',
      '',
    ].join('\n'));
    held.uses = [];
    drawUses();
    surface.goTo(6, 15);
  }

  function drawUses() {
    uses.replaceChildren(...(held.uses.length ? [
      el('p', { class: 'dim' }, 'Also reads these from the library. Bring one in to change it here:'),
      el('ul', {}, held.uses.map((u) => el('li', {},
        el('button', {
          onclick: () => {
            held.uses = held.uses.filter((other) => other !== u);
            setText(`${u.source}\n\n${surface.input.value}`);
            drawUses();
          },
        }, 'Bring in'),
        el('code', { title: u.source }, u.source.split('\n').filter((l) => !l.startsWith('#'))[0])))),
    ] : []));
  }

  // ---- running -------------------------------------------------------------
  async function run() {
    const mine = ++turn.run;
    const text = surface.input.value;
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
    held.run = ran.run;
    held.ran = text;
    held.uses = ran.uses;
    held.info = ran;
    // The figure being written is the last one; a tab already chosen stays.
    if (!ran.figures.some((f) => f.name === held.figure)) {
      held.figure = ran.figures[ran.figures.length - 1].name;
      held.subject = null;
    }
    held.only = 'all';
    for (const f of ran.figures) vocab.names.set(f.name, 'figure');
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
    if (held.run === null) {
      results.replaceChildren(el('div', { class: 'nb-empty' },
        el('h2', { class: 'subject' }, 'Nothing has been run yet'),
        el('p', {}, 'Open a figure, or write one, and press Run. Each answer appears here with '
          + 'every step behind it, from the records it started with to the number.'),
        el('p', {}, 'Running saves nothing. The board keeps its own answers until you save.')));
      return;
    }
    const info = held.info;
    results.replaceChildren(
      ...(info.figures.length > 1 ? [el('div', { class: 'nb-tabs' }, info.figures.map((f) =>
        el('button', {
          'aria-pressed': f.name === held.figure ? 'true' : 'false',
          onclick: () => { held.figure = f.name; held.subject = null; drawResults(); },
        }, f.name)))] : []),
      answersBox, stepsBox);
    await drawAnswers();
  }

  async function drawAnswers() {
    const mine = ++turn.answers;
    const query = new URLSearchParams({
      figure: held.figure, order: held.order, only: held.only, q: held.q,
    });
    const answer = await get(`notebook/runs/${held.run}/answers?${query}`);
    if (mine !== turn.answers || !answersBox.isConnected) return;
    if (answer.status === 410) { await run(); return; }
    if (!answer.ok) { answersBox.replaceChildren(problem(answer, 'The answers could not be read:')); return; }
    const page = answer.body;
    const live = held.info.figures.find((f) => f.name === held.figure).live;

    const search = answersBox.querySelector('input[type="search"]') || el('input', {
      type: 'search', placeholder: 'Find one', 'aria-label': 'find an answer',
      oninput: () => { held.q = search.value; drawAnswers(); },
    });
    if (search.value !== held.q) search.value = held.q;
    const typing = document.activeElement === search;
    const order = el('select', {
      'aria-label': 'order', onchange: () => { held.order = order.value; drawAnswers(); },
    }, [['name', 'By name'], ['high', 'Highest first'], ['low', 'Lowest first']].map(([value, label]) =>
      el('option', { value, selected: held.order === value ? '' : undefined }, label)));
    const narrow = (value, label) => el('button', {
      'aria-pressed': held.only === value ? 'true' : 'false',
      onclick: () => { held.only = held.only === value ? 'all' : value; drawAnswers(); },
    }, label);

    if (held.subject === null && page.answers.length) held.subject = page.answers[0].subject;
    const moved = page.moved > 0;
    // Filtered, because replaceChildren prints a null as the word.
    answersBox.replaceChildren(...[
      el('div', { class: 'nb-bar' },
        el('h2', { class: 'subject' }, few(page.total, 'answer')),
        el('span', { class: 'faint' },
          `from ${few(held.info.records, 'record')} in ${held.info.seconds} s`),
        el('span', { class: 'spacer' }), search, order),
      el('div', { class: 'nb-diffs' },
        moved ? narrow('moved', `${few(page.moved, 'answer')} changed since your last run`) : null,
        live
          ? page.differing
            ? narrow('differing', `${few(page.differing, 'answer differs', 'answers differ')} from the board`)
            : el('span', { class: 'faint' }, 'All the same as the board.')
          : el('span', { class: 'faint' }, 'Not on the board yet, so there is nothing to compare with.')),
      el('div', { class: 'nb-list' }, el('table', {},
        el('thead', {}, el('tr', {},
          el('th', {}, 'Name'), el('th', { class: 'num' }, 'Answer'),
          moved ? el('th', { class: 'num' }, 'Last run') : null,
          live ? el('th', { class: 'num' }, 'On the board') : null)),
        el('tbody', {}, page.answers.map((a) => el('tr', {
          class: a.subject === held.subject ? 'chosen' : '',
          onclick: () => choose(a.subject),
        },
        el('td', {}, el('button', {
          class: 'nb-name', 'aria-pressed': a.subject === held.subject ? 'true' : 'false',
        }, a.name)),
        el('td', { class: 'num strong' }, a.display ?? el('span', { class: 'faint' }, 'no answer'),
          a.level ? el('span', { class: 'nb-word' }, a.level) : null),
        moved ? el('td', { class: 'num' }, a.was ?? '') : null,
        live ? el('td', { class: `num${a.differs ? ' differs' : ''}` }, a.live ?? 'none') : null))))),
      page.answers.length < page.matching
        ? el('p', { class: 'faint' }, `Showing ${few(page.answers.length, 'answer')} of ${page.matching.toLocaleString('en')}. Search to find the others.`)
        : null,
      page.matching === 0 ? el('p', { class: 'dim' }, 'No answer matches.') : null,
    ].filter((node) => node !== null));
    const chosen = answersBox.querySelector('tr.chosen');
    if (chosen) {
      // The list scrolls inside itself; scrollIntoView would move the page too.
      const list = answersBox.querySelector('.nb-list');
      list.scrollTop = chosen.offsetTop - list.clientHeight / 2;
    }
    if (typing) search.focus();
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
    if (held.subject === null) { stepsBox.replaceChildren(); return; }
    const answer = await fetchSteps(held.figure, held.subject);
    if (mine !== turn.steps || !stepsBox.isConnected) return;
    if (answer.status === 404) {
      stepsBox.replaceChildren(el('p', { class: 'dim' },
        'The one you were looking at has no answer in this run. Choose another above.'));
      return;
    }
    if (!answer.ok) { stepsBox.replaceChildren(problem(answer, 'The steps could not be read:')); return; }
    const found = answer.body;
    stepsBox.replaceChildren(
      el('h2', { class: 'subject nb-how' }, 'How ', found.subject_name, ' gets ', found.result ?? 'no answer'),
      ...workings(found));
  }

  function fetchSteps(figure, subject) {
    return get(`notebook/runs/${held.run}/steps?${new URLSearchParams({ figure, subject })}`);
  }

  function workings(found) {
    const alone = found.sections.length === 1;
    let number = 0;
    const above = new Set(found.sections.map((s) => s.figure));
    return found.sections.map((section, at) => {
      const last = at === found.sections.length - 1;
      return el('div', { class: `nb-section${last ? ' last' : ''}` },
        alone ? null : el('div', { class: 'nb-section-head' },
          el('h3', {}, last ? 'Then, ' : at === 0 ? 'First, ' : 'Next, ', el('code', {}, section.figure)),
          section.doc ? el('p', { class: 'dim' }, section.doc) : null),
        el('ol', { class: 'nb-steps' }, section.steps.map((step) => {
          number += 1;
          return stepItem(step, number, above);
        })),
        el('div', { class: 'nb-answer' },
          el('span', {}, section.title),
          el('strong', {}, section.result ?? 'no answer'),
          section.level ? el('span', { class: 'nb-word' }, section.level) : null));
    });
  }

  function stepItem(step, number, above) {
    const point = (on) => surface.mark(on ? step.line : null);
    const narrows = step.before !== null && step.after !== null;
    return el('li', {
      class: `nb-step ${step.kind}`, value: String(number),
      onmouseenter: () => point(true), onmouseleave: () => point(false),
    },
    el('div', { class: 'nb-step-head' },
      el('div', {},
        el('h4', {}, step.title),
        step.line !== null
          ? el('button', {
            class: 'nb-code', title: `Go to line ${step.line}`,
            onclick: () => surface.goTo(step.line),
          }, step.set && narrows ? `${step.set}: ` : '', step.code)
          : el('span', { class: 'nb-code' }, step.set && narrows ? `${step.set}: ` : '', step.code)),
      narrows ? funnel(step) : step.result !== null || step.kind === 'read'
        ? el('strong', { class: 'nb-result' }, step.result ?? 'no answer') : null),
    step.warnings.map((text) => el('p', { class: 'nb-warn' }, text)),
    step.written !== null ? el('div', { class: 'nb-sum' },
      el('div', {}, step.worked, ' = ', el('strong', {}, step.result ?? 'no answer'))) : null,
    step.checks.length ? checks(step) : null,
    // A single value whose own workings sit just above needs no table here.
    step.kind === 'figures' && step.kept.total === 1 && above.has(step.kept.rows[0].figure)
      ? null : listings(step));
  }

  function funnel(step) {
    const added = step.kind === 'add';
    const [part, whole] = added ? [step.before, step.after] : [step.after, step.before];
    return el('div', { class: 'nb-funnel' },
      el('span', {}, step.before.toLocaleString('en'), el('span', { class: 'faint' }, added ? ' up to ' : ' down to '),
        el('strong', {}, step.after.toLocaleString('en'))),
      // Geometry, like the sparkline: both numbers are printed beside it.
      el('span', { class: 'nb-meter', 'aria-hidden': 'true' },
        el('span', { style: `width:${whole ? Math.max(part ? 1.5 : 0, (part / whole) * 100) : 0}%` })));
  }

  function checks(step) {
    return el('table', { class: 'nb-checks' }, el('tbody', {}, step.checks.map((check) =>
      el('tr', { class: check.verdict },
        el('td', {}, el('code', {}, check.text)),
        el('td', { class: 'mono' }, check.worked ?? ''),
        el('td', {}, VERDICTS[check.verdict])))));
  }

  function listings(step) {
    const out = [];
    if (step.left_out && step.left_out.total) {
      const label = step.kind === 'choose'
        ? `${few(step.left_out.total, 'record')} filed under nobody`
        : `${few(step.left_out.total, 'record')} left out`;
      out.push(folded(label, step, step.left_out, step.left_out.total <= 40, 'out'));
    }
    if (step.kept && step.kept.total) {
      if (step.kind === 'read' || step.kind === 'figures') {
        out.push(ledger(step, step.kept, ''));
      } else {
        out.push(folded(`${few(step.kept.total, 'record')} ${step.kind === 'add' ? 'added' : 'kept'}`,
          step, step.kept, false, ''));
      }
    }
    return out;
  }

  function folded(label, step, listing, open, tone) {
    // Built on first opening: a step can hold two hundred rows a side, and
    // most are never looked at.
    const box = el('details', { class: `nb-fold ${tone}`, open: open ? '' : undefined },
      el('summary', {}, label));
    const fill = () => { if (box.children.length === 1) box.append(ledger(step, listing, tone)); };
    box.addEventListener('toggle', () => { if (box.open) fill(); });
    if (open) fill();
    return box;
  }

  function ledger(step, listing, tone) {
    const reads = tone !== 'out' && (step.kind === 'read' || step.kind === 'figures');
    const counting = step.kind === 'read' && step.value_column === null;
    const hasValue = reads && step.value_column !== null;
    const running = reads && step.running;
    const width = 1 + step.columns.length + (hasValue ? 1 : 0) + (running ? 1 : 0);
    const body = el('tbody', {});
    const more = el('button', { class: 'nb-more' });
    const foot = el('tbody', {}, el('tr', {}, el('td', { colspan: String(width) }, more)));
    let shown = 0;

    const row = (r) => {
      const line = el('tr', { class: r.picked ? 'picked' : '' },
        el('td', {}, r.figure
          ? el('button', { class: 'nb-name', onclick: () => nested(line, r, width) }, r.title ?? r.key)
          : step.record_kind
            ? el('a', { href: `#/facts/${encodeURIComponent(step.record_kind)}/${encodeURIComponent(r.key)}` }, r.title ?? r.key)
            : (r.title ?? r.key)),
        r.cells.map((cell) => el('td', { class: 'mono' },
          cell === null ? el('span', { class: 'nb-unset' }, 'not set') : cell === '' ? '""' : cell)),
        hasValue ? el('td', { class: 'num mono' }, r.value ?? el('span', { class: 'nb-unset' }, 'not set')) : null,
        running ? el('td', { class: 'num mono dim' }, r.running ?? '') : null);
      return line;
    };
    const reveal = (upTo) => {
      body.append(...listing.rows.slice(shown, upTo).map(row));
      shown = Math.min(upTo, listing.rows.length);
      foot.hidden = shown >= listing.rows.length;
      more.textContent = `Show ${(listing.rows.length - shown).toLocaleString('en')} more`;
    };
    more.addEventListener('click', () => reveal(listing.rows.length));
    // One row over the fold is shown, not hidden behind a button for itself.
    reveal(listing.rows.length <= FIRST_ROWS + 2 ? listing.rows.length : FIRST_ROWS);

    return el('div', { class: `nb-ledger ${tone}` },
      el('div', { class: 'nb-scroll' }, el('table', {},
        el('thead', {}, el('tr', {},
          el('th', {}, step.kind === 'figures' ? 'From' : 'Record'),
          step.columns.map((c) => el('th', {}, c)),
          hasValue ? el('th', { class: 'num' }, step.value_column) : null,
          running ? el('th', { class: 'num' }, counting ? 'count so far' : 'total so far') : null)),
        body,
        foot,
        reads && step.result !== null && listing.total > 1
          ? el('tfoot', {}, el('tr', {},
            el('td', { colspan: String(width - 1) }, few(listing.total, step.kind === 'figures' ? 'value' : 'record')),
            el('td', { class: 'num mono' }, step.result)))
          : null)),
      listing.rows.length < listing.total
        ? el('p', { class: 'faint' }, `The first ${listing.rows.length} of ${listing.total.toLocaleString('en')} are listed; all of them are counted.`)
        : null);
  }

  async function nested(line, r, width) {
    // A part worked out by another figure opens under its own row.
    if (line.nextSibling && line.nextSibling.classList.contains('nb-nested')) {
      line.nextSibling.remove();
      return;
    }
    const cell = el('td', { colspan: String(width) }, el('p', { class: 'faint' }, 'Loading…'));
    line.after(el('tr', { class: 'nb-nested' }, cell));
    const answer = await fetchSteps(r.figure, r.subject);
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
    const now = await get('source');
    if (!now.ok) { fault.replaceChildren(problem(now, 'The library could not be read:')); return; }
    stageDraft(now.body.fingerprint, merged.body.source);
    location.hash = '#/edit';
  }

  drawUses();
  markStale();
  const asked = params.get('open');
  if (asked) {
    history.replaceState(null, '', '#/notebook'); // a reload must not reopen it over later edits
    setTimeout(() => openFigure(asked), 0);
  } else {
    setTimeout(() => drawResults(), 0);
  }

  return [el('div', { class: 'nb' },
    el('div', { class: 'nb-write' },
      el('div', { class: 'nb-bar' }, picker,
        el('button', { onclick: startNew }, 'New figure'),
        el('span', { class: 'spacer' }),
        el('span', { class: 'faint nb-key' }, navigator.platform.startsWith('Mac') ? '⌘ Enter' : 'Ctrl Enter'),
        runButton),
      surface.shell, fault, uses,
      el('div', { class: 'nb-bar' }, reviewButton,
        el('span', { class: 'faint' }, 'Shows what would change in the library before anything is saved.'))),
    el('div', { class: 'nb-read' }, stale, results))];
}
