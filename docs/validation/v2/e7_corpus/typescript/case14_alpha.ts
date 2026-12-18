export type AlphaHandler<S> = (state: S) => void;
export function alphaInvoke<S>(h: AlphaHandler<S>, s: S) { h(s); }
