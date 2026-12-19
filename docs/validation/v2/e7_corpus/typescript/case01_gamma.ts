export class Gamma<T> {
  build(input: T) { return this.finish(input); }
  finish(input: T) { return input; }
}
