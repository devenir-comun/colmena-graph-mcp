export interface BetaShape { area(): number; }
export class BetaCircle implements BetaShape {
  area() { return 1; }
}
