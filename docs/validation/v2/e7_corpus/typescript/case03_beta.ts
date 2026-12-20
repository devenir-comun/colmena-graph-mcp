export function betaText(name: string) {
  return `hi ${name} ${betaHelper()}`;
}
function betaHelper() { return 1; }
