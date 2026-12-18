export function alphaText(name: string) {
  return `hi ${name} ${alphaHelper()}`;
}
function alphaHelper() { return 1; }
