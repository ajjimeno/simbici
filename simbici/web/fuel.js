// Eat and drink reminders on long rides (Rider tab → Eat & drink reminders): a few sips every
// 15 minutes of riding, and every 30 minutes half the hour's carbohydrate (fuel_carbs_h, the
// same figure as the route estimate's "Time & food"). Counted on the ride clock, so a pause
// or auto-pause holds them back. Pure: the page shows or says what update() answers.

export const DRINK_EVERY_S = 15 * 60;
export const EAT_EVERY_S = 30 * 60;

export class FuelReminders {
  constructor(carbsH = 60) { this.carbsH = carbsH; this.reset(); }

  reset() { this.nextDrink = DRINK_EVERY_S; this.nextEat = EAT_EVERY_S; this.last = 0; }

  // `elapsed`: the ride's clock (s). Answers the reminders now due, eat first: [{kind, grams?}].
  // A clock that went back is a new ride; one that jumped ahead gives each reminder once.
  update(elapsed) {
    if (!(elapsed >= 0)) return [];
    if (elapsed < this.last) this.reset();
    this.last = elapsed;
    const out = [];
    if (elapsed >= this.nextEat) {
      out.push({ kind: 'eat', grams: Math.round(this.carbsH * EAT_EVERY_S / 3600 / 5) * 5 });
      while (this.nextEat <= elapsed) this.nextEat += EAT_EVERY_S;
    }
    if (elapsed >= this.nextDrink) {
      if (!out.length) out.push({ kind: 'drink' });    // eating time says drink too
      while (this.nextDrink <= elapsed) this.nextDrink += DRINK_EVERY_S;
    }
    return out;
  }
}
