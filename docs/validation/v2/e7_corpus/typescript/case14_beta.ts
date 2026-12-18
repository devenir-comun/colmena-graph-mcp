export type BetaHandler<S> = (state: S) => void;
export function betaInvoke<S>(h: BetaHandler<S>, s: S) { h(s); }
