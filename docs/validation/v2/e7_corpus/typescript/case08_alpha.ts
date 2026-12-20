export interface AlphaShape { area(): number; }
export class AlphaCircle implements AlphaShape {
  area() { return 1; }
}
