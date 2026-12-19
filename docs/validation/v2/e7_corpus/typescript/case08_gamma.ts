export interface GammaShape { area(): number; }
export class GammaCircle implements GammaShape {
  area() { return 1; }
}
