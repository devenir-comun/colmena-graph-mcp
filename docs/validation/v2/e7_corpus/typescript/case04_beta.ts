export function betaCalc(a: number, b: number) {
  const ok = /ab+c/.test('abbbc');
  return ok ? a / b : 0;
}
