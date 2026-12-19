export type GammaHandler<S> = (state: S) => void;
export function gammaInvoke<S>(h: GammaHandler<S>, s: S) { h(s); }
