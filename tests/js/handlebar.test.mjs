// Where the handlebar's highlight goes next (simbici/web/handlebar.js) under node, run by
// tests/test_controls.py.
import assert from 'node:assert/strict';

const { pick, signature, unique } = await import(new URL('../../simbici/web/handlebar.js', import.meta.url));

// a page like the Routes tab: tabs on top, three rows of two cards, a footer over the bottom
const at = (x, y, w, h, group) => ({ x, y, w, h, group });
const page = [
  at(200, 10, 80, 30, 'tabs'), at(300, 10, 80, 30, 'tabs'),
  at(0, 100, 300, 100, 'list'), at(320, 100, 300, 100, 'list'),
  at(0, 220, 300, 100, 'list'), at(320, 220, 300, 100, 'list'),
  at(0, 900, 300, 100, 'list'),                                   // below the fold, under the footer
  at(500, 400, 100, 40, 'footer'),
];
const go = (i, dir) => pick(page[i], page, dir);
assert.equal(go(2, 'right'), 3);
assert.equal(go(3, 'left'), 2);
assert.equal(go(2, 'left'), -1);
assert.equal(go(2, 'down'), 4);
assert.equal(go(5, 'up'), 3);
assert.equal(go(5, 'down'), 6);           // the rest of the list before the footer, though it is nearer
assert.equal(go(6, 'down'), -1);
assert.equal(go(6, 'up'), 4);
assert.equal(go(2, 'up'), 0);             // out of the list only at its end
assert.equal(go(0, 'right'), 1);
assert.equal(go(1, 'down'), 3);
assert.equal(go(7, 'up'), 5);

// the delete button inside a card is reached from the card, and leads back to it
const card = [at(0, 0, 300, 100, 'l'), at(270, 5, 20, 20, 'l'), at(320, 0, 300, 100, 'l')];
assert.equal(pick(card[0], card, 'right'), 1);
assert.equal(pick(card[0], card, 'up'), -1);          // never by going up
assert.equal(pick(card[1], card, 'left'), 0);
assert.equal(pick(card[1], card, 'right'), 2);

// a control in a redrawn panel is recognised by its id or its data, not by the element
const el = (o) => ({ id: '', tagName: 'BUTTON', dataset: {}, textContent: '', parentElement: null, ...o });
assert.equal(signature(el({ id: 'x' })), '#x');
assert.equal(signature(el({ dataset: { act: 'plus' }, textContent: '5' })), signature(el({ dataset: { act: 'plus' }, textContent: '6' })));
assert.notEqual(signature(el({ dataset: { act: 'plus' } })), signature(el({ dataset: { act: 'minus' } })));
// the same button in the next row of a list without ids is not "the same" control
assert.equal(unique(el({ dataset: { act: 'del', i: '0' } })), false);
assert.equal(unique(el({ dataset: { id: 'p1' } })), true);
assert.equal(unique(el({ id: 'x' })), true);
console.log('ok');
