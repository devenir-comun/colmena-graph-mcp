"""E7 corpus generator (validation v2): adversarial parser cases.

Writes docs/validation/v2/e7_corpus/<lang>/<case>_<variant>.<ext> plus
labels.json. Each case template is instantiated with renamed symbols
(Alpha/Beta/Gamma/Delta) so every file's expected symbols are known by
construction. Templates repeat *structures* with different names —
feature coverage, not 400 unique structures (see DEVIATIONS.md).
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs" / "validation" / "v2" / "e7_corpus"
VARIANTS = [("Alpha", "alpha"), ("Beta", "beta"), ("Gamma", "gamma")]

# Each case: (ext, source, functions[(qualname, leaf)], classes[(qualname, leaf)])
# Placeholders: {A} ClassName, {a} lower_name, {F} function_name (= {a}Fn style built in template)

PY = ".py"
PYTHON_CASES = [
    (PY, "@dec_{a}\nasync def {a}_fetch():\n    await {a}_helper()\nasync def {a}_helper():\n    pass\n",
     [("{a}_fetch", "{a}_fetch"), ("{a}_helper", "{a}_helper")], []),
    (PY, "def {a}_outer():\n    def {a}_inner():\n        return {a}_leaf()\n    return {a}_inner\ndef {a}_leaf():\n    pass\n",
     [("{a}_outer", "{a}_outer"), ("{a}_outer.{a}_inner", "{a}_inner"), ("{a}_leaf", "{a}_leaf")], []),
    (PY, "class {A}:\n    def method_one(self):\n        return self.method_two()\n    def method_two(self):\n        return 1\n",
     [("{A}.method_one", "method_one"), ("{A}.method_two", "method_two")], [("{A}", "{A}")]),
    (PY, "\"\"\"def ghost_{a}(): pass\"\"\"\n# def ghost2_{a}(): pass\ndef {a}_real():\n    s = 'def ghost3_{a}():'\n    return s\n",
     [("{a}_real", "{a}_real")], []),
    (PY, "def {a}_use():\n    if (n := {a}_value()) > 0:\n        return n\n    return 0\ndef {a}_value():\n    return 1\n",
     [("{a}_use", "{a}_use"), ("{a}_value", "{a}_value")], []),
    (PY, "def {a}_find(items):\n    return [x for x in items if check_{a}(x)]\ndef check_{a}(x):\n    return True\n",
     [("{a}_find", "{a}_find"), ("check_{a}", "check_{a}")], []),
    (PY, "class {A}:\n    @property\n    def size(self):\n        return 1\n    @staticmethod\n    def make():\n        return {A}()\n    @classmethod\n    def create(cls):\n        return cls()\n",
     [("{A}.size", "size"), ("{A}.make", "make"), ("{A}.create", "create")], [("{A}", "{A}")]),
    (PY, "def {a}_gen(n):\n    for i in range(n):\n        yield i\n",
     [("{a}_gen", "{a}_gen")], []),
    (PY, "class {A}:\n    def process(self):\n        return 1\nclass {A}Helper:\n    def process(self):\n        return 2\n",
     [("{A}.process", "process"), ("{A}Helper.process", "process")], [("{A}", "{A}"), ("{A}Helper", "{A}Helper")]),
    (PY, "class {A}:\n    def __init__(self, x):\n        self.x = x\n    def __repr__(self):\n        return f'{A}({self.x})'\n",
     [("{A}.__init__", "__init__"), ("{A}.__repr__", "__repr__")], [("{A}", "{A}")]),
    (PY, "def {a}_msg():\n    return f'value={helper_{a}()}'\ndef helper_{a}():\n    return 1\n",
     [("{a}_msg", "{a}_msg"), ("helper_{a}", "helper_{a}")], []),
    (PY, "def {a}_match(v):\n    match v:\n        case int() as n:\n            return n\n        case _:\n            return 0\n",
     [("{a}_match", "{a}_match")], []),
    (PY, "async def {a}_run():\n    async with ctx_{a}():\n        await step_{a}()\ndef step_{a}():\n    pass\nclass ctx_{a}:\n    async def __aenter__(self):\n        return self\n    async def __aexit__(self, *args):\n        return False\n",
     [("{a}_run", "{a}_run"), ("step_{a}", "step_{a}"), ("ctx_{a}.__aenter__", "__aenter__"), ("ctx_{a}.__aexit__", "__aexit__")], [("ctx_{a}", "ctx_{a}")]),
    (PY, "def {a}_outer2():\n    class Inner:\n        def run(self):\n            return 1\n    return Inner\n",
     [("{a}_outer2", "{a}_outer2"), ("{a}_outer2.Inner.run", "run")], [("{a}_outer2.Inner", "Inner")]),
    (PY, "try:\n    import missing_{a}\nexcept ImportError:\n    missing_{a} = None\ndef {a}_load():\n    return missing_{a}\n",
     [("{a}_load", "{a}_load")], []),
    (PY, "def {a}_typed(x: int) -> str:\n    return str(x)\n",
     [("{a}_typed", "{a}_typed")], []),
    (PY, "_dec = lambda f: f\n@_dec\ndef {a}_wrapped():\n    return 1\n",
     [("{a}_wrapped", "{a}_wrapped")], []),
]

TS = ".ts"
TYPESCRIPT_CASES = [
    (TS, "export const {a}Arrow = (x: number) => x + 1;\nexport function {a}Fn(x: number): number { return {a}Arrow(x); }\n",
     [("{a}Arrow", "{a}Arrow"), ("{a}Fn", "{a}Fn")], []),
    (TS, "export class {A}<T> {\n  build(input: T) { return this.finish(input); }\n  finish(input: T) { return input; }\n}\n",
     [("{A}.build", "build"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (".tsx", "export function {A}View() {\n  return <div>{helper{A}()}</div>;\n}\nfunction helper{A}() { return 1; }\n",
     [("{A}View", "{A}View"), ("helper{A}", "helper{A}")], []),
    (TS, "export function {a}Text(name: string) {\n  return `hi ${name} ${{a}Helper()}`;\n}\nfunction {a}Helper() { return 1; }\n",
     [("{a}Text", "{a}Text"), ("{a}Helper", "{a}Helper")], []),
    (TS, "export function {a}Calc(a: number, b: number) {\n  const ok = /ab+c/.test('abbbc');\n  return ok ? a / b : 0;\n}\n",
     [("{a}Calc", "{a}Calc")], []),
    (TS, "// function ghost{A}() {}\nconst s = 'function ghostString{A}() {}';\nexport function {a}Real() { return s; }\n",
     [("{a}Real", "{a}Real")], []),
    (TS, "export async function {a}Load(input: Promise<number>) { return input; }\n",
     [("{a}Load", "{a}Load")], []),
    (TS, "function {a}Outer() {\n  const inner = () => { return 1; };\n  return inner();\n}\n",
     [("{a}Outer", "{a}Outer")], []),
    (TS, "export interface {A}Shape { area(): number; }\nexport class {A}Circle implements {A}Shape {\n  area() { return 1; }\n}\n",
     [("{A}Circle.area", "area")], [("{A}Shape", "{A}Shape"), ("{A}Circle", "{A}Circle")]),
    (TS, "export enum {A}Kind { One, Two }\nexport function {a}KindName(k: {A}Kind) { return k; }\n",
     [("{a}KindName", "{a}KindName")], [("{A}Kind", "{A}Kind")]),
    (".tsx", "export function {A}List() {\n  return <ul>{items{A}()}</ul>;\n}\nfunction items{A}() { return []; }\n",
     [("{A}List", "{A}List"), ("items{A}", "items{A}")], []),
    (TS, "export function {a}Generic<T extends { length: number }>(xs: T) { return xs.length; }\n",
     [("{a}Generic", "{a}Generic")], []),
    (".jsx", "export function {A}Badge() { return <span>profiler's choice</span>; }\nexport function {a}After() { return 1; }\n",
     [("{A}Badge", "{A}Badge"), ("{a}After", "{a}After")], []),
    (TS, "const {a}Config = { run() { return 1; } };\nexport function {a}Top() { return {a}Config.run(); }\n",
     [("{a}Top", "{a}Top")], []),
    (TS, "export type {A}Handler<S> = (state: S) => void;\nexport function {a}Invoke<S>(h: {A}Handler<S>, s: S) { h(s); }\n",
     [("{a}Invoke", "{a}Invoke")], [("{A}Handler", "{A}Handler")]),
    (TS, "class {A} {\n  static create() { return new {A}(); }\n  async fetchData() { return 1; }\n}\n",
     [("{A}.create", "create"), ("{A}.fetchData", "fetchData")], [("{A}", "{A}")]),
    (TS, "export function {a}Nested() {\n  function inner{A}() { return 2; }\n  return inner{A}();\n}\n",
     [("{a}Nested", "{a}Nested"), ("inner{A}", "inner{A}")], []),
]

GO = ".go"
GO_CASES = [
    (GO, "package x\nfunc {A}Export() int { return {a}Helper() }\nfunc {a}Helper() int { return 1 }\n",
     [("{A}Export", "{A}Export"), ("{a}Helper", "{a}Helper")], []),
    (GO, "package x\ntype {A} struct{}\nfunc (a *{A}) Run() int { return a.finish() }\nfunc (a *{A}) finish() int { return 1 }\n",
     [("{A}.Run", "Run"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (GO, "package x\nfunc {a}Pick[T any](v T) T { return v }\n",
     [("{a}Pick", "{a}Pick")], []),
    (GO, "package x\nvar RawS = `a\\`\nfunc {A}After() {}\n",
     [("{A}After", "{A}After")], []),
    (GO, "package x\nfunc {A}Make() func() int {\n  n := 0\n  return func() int { n++; return n }\n}\n",
     [("{A}Make", "{A}Make")], []),
    (GO, "package x\n// func Ghost{A}() {}\nvar s = \"func ghostString{A}() {}\"\nfunc {A}Real() string { return s }\n",
     [("{A}Real", "{A}Real")], []),
    (GO, "package x\ntype {A} interface { Do() int }\ntype impl{A} struct{}\nfunc (i *impl{A}) Do() int { return 1 }\n",
     [("impl{A}.Do", "Do")], [("{A}", "{A}"), ("impl{A}", "impl{A}")]),
    (GO, "package x\nfunc {A}Named() (n int, err error) {\n  n = 1\n  return n, nil\n}\n",
     [("{A}Named", "{A}Named")], []),
    (GO, "package x\nfunc {A}Loop(items []int) int {\n  total := 0\n  for _, v := range items { total += v }\n  return total\n}\n",
     [("{A}Loop", "{A}Loop")], []),
    (GO, "package x\nimport \"fmt\"\nfunc {A}Print() { fmt.Println({a}Value()) }\nfunc {a}Value() int { return 1 }\n",
     [("{A}Print", "{A}Print"), ("{a}Value", "{a}Value")], []),
    (GO, "package x\ntype {A}Config struct { Name string }\nfunc {A}NewConfig() *{A}Config { return &{A}Config{} }\n",
     [("{A}NewConfig", "{A}NewConfig")], [("{A}Config", "{A}Config")]),
    (GO, "package x\nfunc {A}Go() {\n  ch := make(chan int)\n  go func() { ch <- 1 }()\n  <-ch\n}\n",
     [("{A}Go", "{A}Go")], []),
    (GO, "package x\nconst tmpl = `line1\nfunc Ghost{A}() {}\nline3`\nfunc {A}Tmpl() string { return tmpl }\n",
     [("{A}Tmpl", "{A}Tmpl")], []),
    (GO, "package x\nfunc {A}Defer() (err error) {\n  defer func() { err = nil }()\n  return nil\n}\n",
     [("{A}Defer", "{A}Defer")], []),
    (GO, "package x\nfunc {A}Generic2[K comparable, V any](m map[K]V) int { return len(m) }\n",
     [("{A}Generic2", "{A}Generic2")], []),
    (GO, "package x\ntype {A}Box[T any] struct{ v T }\nfunc (b *{A}Box[T]) Get() T { return b.v }\n",
     [("{A}Box.Get", "Get")], [("{A}Box", "{A}Box")]),
    (GO, "package x\nfunc {A}Switch(v any) int {\n  switch x := v.(type) {\n  case int:\n    return x\n  default:\n    return 0\n  }\n}\n",
     [("{A}Switch", "{A}Switch")], []),
]

RS = ".rs"
RUST_CASES = [
    (RS, "pub fn {a}_first() -> i32 { {a}_second() }\npub fn {a}_second() -> i32 { 1 }\n",
     [("{a}_first", "{a}_first"), ("{a}_second", "{a}_second")], []),
    (RS, "pub struct {A};\nimpl {A} {\n    pub fn run(&self) -> i32 { self.finish() }\n    fn finish(&self) -> i32 { 1 }\n}\n",
     [("{A}.run", "run"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (RS, "pub trait {A}Trait { fn act(&self) -> i32; }\n",
     [], [("{A}Trait", "{A}Trait")]),
    (RS, "pub fn {a}_first<'a>(x: &'a str) -> &'a str { x }\npub fn {a}_static(x: &'static str) -> &'static str { x }\n",
     [("{a}_first", "{a}_first"), ("{a}_static", "{a}_static")], []),
    (RS, "pub const Q: char = '\"';\npub fn {a}_after() {}\n",
     [("{a}_after", "{a}_after")], []),
    (RS, "pub const S: &str = r#\"fn ghost_{a}() {}\"#;\npub fn {a}_real() {}\n",
     [("{a}_real", "{a}_real")], []),
    (RS, "macro_rules! {a}_make { () => { fn made_{a}() {} } }\npub fn {a}_real2() {}\n",
     [("{a}_real2", "{a}_real2")], []),
    (RS, "pub async fn {a}_load() -> i32 { 1 }\n",
     [("{a}_load", "{a}_load")], []),
    (RS, "pub mod {a}_mod {\n    pub fn inside() -> i32 { 1 }\n}\n",
     [("{a}_mod.inside", "inside")], []),
    (RS, "// pub fn ghost_{a}() {}\n/* fn ghost2_{a}() {} */\npub fn {a}_real3() {}\n",
     [("{a}_real3", "{a}_real3")], []),
    (RS, "/* outer /* inner */ still comment {a} */\npub fn {a}_after_comment() {}\n",
     [("{a}_after_comment", "{a}_after_comment")], []),
    (RS, "pub fn {a}_generic<T: Clone>(v: T) -> T { v.clone() }\n",
     [("{a}_generic", "{a}_generic")], []),
    (RS, "pub fn {a}_closures() -> i32 { let f = |x: i32| x + 1; f(1) }\n",
     [("{a}_closures", "{a}_closures")], []),
    (RS, "pub enum {A}Kind { One, Two }\npub fn {a}_kind(k: {A}Kind) -> i32 { match k { {A}Kind::One => 1, _ => 2 } }\n",
     [("{a}_kind", "{a}_kind")], [("{A}Kind", "{A}Kind")]),
    (RS, "impl {A}2Trait for {A}2 { fn act(&self) -> i32 { 1 } }\npub struct {A}2;\npub trait {A}2Trait { fn act(&self) -> i32; }\n",
     [("{A}2.act", "act")], [("{A}2", "{A}2"), ("{A}2Trait", "{A}2Trait")]),
    (RS, "pub const B: u8 = b'\"';\npub const E: char = '\\'';\npub fn {a}_bytes() {}\n",
     [("{a}_bytes", "{a}_bytes")], []),
    (RS, "pub fn {a}_nested() -> i32 { fn inner() -> i32 { 1 } inner() }\n",
     [("{a}_nested", "{a}_nested")], []),
]

JAVA = ".java"
JAVA_CASES = [
    (JAVA, "class {A} {\n  int run() { return finish(); }\n  int finish() { return 1; }\n}\n",
     [("{A}.run", "run"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (JAVA, "class {A} {\n  String text() { return \"\"\"\n    class Ghost{A} { void ghost() {} }\n    \"\"\"; }\n}\n",
     [("{A}.text", "text")], [("{A}", "{A}")]),
    (JAVA, "interface {A}Service { int act(); }\nclass {A}Impl implements {A}Service {\n  public int act() { return 1; }\n}\n",
     [("{A}Impl.act", "act")], [("{A}Service", "{A}Service"), ("{A}Impl", "{A}Impl")]),
    (JAVA, "class {A} {\n  static <T> T pick(T v) { return v; }\n}\n",
     [("{A}.pick", "pick")], [("{A}", "{A}")]),
    (JAVA, "enum {A}Kind { ONE, TWO }\nclass {A}Use {\n  int val({A}Kind k) { return 1; }\n}\n",
     [("{A}Use.val", "val")], [("{A}Kind", "{A}Kind"), ("{A}Use", "{A}Use")]),
    (JAVA, "class {A} {\n  int compute() { java.util.function.Supplier<Integer> s = () -> 1; return s.get(); }\n}\n",
     [("{A}.compute", "compute")], [("{A}", "{A}")]),
    (JAVA, "// class Ghost{A} {}\nclass {A} {\n  String s = \"class Ghost2{A} {}\";\n  void real() {}\n}\n",
     [("{A}.real", "real")], [("{A}", "{A}")]),
    (JAVA, "class {A} {\n  static class Inner {\n    void run() {}\n  }\n  void outer() { new Inner().run(); }\n}\n",
     [("{A}.Inner.run", "run"), ("{A}.outer", "outer")], [("{A}", "{A}"), ("{A}.Inner", "Inner")]),
    (JAVA, "abstract class {A} {\n  abstract int act();\n  int template() { return act(); }\n}\n",
     [("{A}.act", "act"), ("{A}.template", "template")], [("{A}", "{A}")]),
    (JAVA, "record {A}Point(int x, int y) {}\nclass {A}Use2 {\n  int sum({A}Point p) { return p.x() + p.y(); }\n}\n",
     [("{A}Use2.sum", "sum")], [("{A}Point", "{A}Point"), ("{A}Use2", "{A}Use2")]),
    (JAVA, "class {A} {\n  char quote = '\"';\n  void after() {}\n}\n",
     [("{A}.after", "after")], [("{A}", "{A}")]),
    (JAVA, "@Deprecated\nclass {A} {\n  @Override public String toString() { return \"{a}\"; }\n}\n",
     [("{A}.toString", "toString")], [("{A}", "{A}")]),
    (JAVA, "class {A}<T> {\n  T value;\n  T get() { return value; }\n}\n",
     [("{A}.get", "get")], [("{A}", "{A}")]),
    (JAVA, "class {A} {\n  void sync() { synchronized (this) { notifyAll(); } }\n}\n",
     [("{A}.sync", "sync")], [("{A}", "{A}")]),
    (JAVA, "sealed interface {A}Shape permits {A}Circle {}\nfinal class {A}Circle implements {A}Shape {}\n",
     [], [("{A}Shape", "{A}Shape"), ("{A}Circle", "{A}Circle")]),
    (JAVA, "class {A} {\n  int[] arr() { return new int[] {1, 2}; }\n  void use() { arr(); }\n}\n",
     [("{A}.arr", "arr"), ("{A}.use", "use")], [("{A}", "{A}")]),
    (JAVA, "class {A} {\n  void multi() throws Exception {\n    try { act(); } catch (Exception e) { throw e; }\n  }\n  void act() {}\n}\n",
     [("{A}.multi", "multi"), ("{A}.act", "act")], [("{A}", "{A}")]),
]

KT = ".kt"
KOTLIN_CASES = [
    (KT, "class {A} {\n  fun run(): Int { return finish() }\n  fun finish(): Int { return 1 }\n}\n",
     [("{A}.run", "run"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (KT, "data class {A}Point(val x: Int, val y: Int)\nfun {a}Sum(p: {A}Point): Int = p.x + p.y\n",
     [("{a}Sum", "{a}Sum")], [("{A}Point", "{A}Point")]),
    (KT, "object {A}Registry {\n  fun get(): Int { return 1 }\n}\n",
     [("{A}Registry.get", "get")], [("{A}Registry", "{A}Registry")]),
    (KT, "fun String.{a}Shout(): String = uppercase()\n",
     [("{a}Shout", "{a}Shout")], []),
    (KT, "/* outer /* inner */ still comment {a} */\nfun {a}AfterComment(): Int = 1\n",
     [("{a}AfterComment", "{a}AfterComment")], []),
    (KT, "class {A} {\n  val text = \"\"\"\n    fun ghost{A}() {}\n    \"\"\"\n  fun real(): String = text\n}\n",
     [("{A}.real", "real")], [("{A}", "{A}")]),
    (KT, "interface {A}Service { fun act(): Int }\nclass {A}Impl : {A}Service { override fun act(): Int = 1 }\n",
     [("{A}Impl.act", "act")], [("{A}Service", "{A}Service"), ("{A}Impl", "{A}Impl")]),
    (KT, "fun <T> {a}Pick(v: T): T = v\n",
     [("{a}Pick", "{a}Pick")], []),
    (KT, "// fun ghost{A}() {}\nfun {a}Real(): Int = 1\n",
     [("{a}Real", "{a}Real")], []),
    (KT, "class {A} {\n  fun compute(): Int { val f = { x: Int -> x + 1 }; return f(1) }\n}\n",
     [("{A}.compute", "compute")], [("{A}", "{A}")]),
    (KT, "sealed class {A}Result\nobject {A}Ok : {A}Result()\nobject {A}Err : {A}Result()\n",
     [], [("{A}Result", "{A}Result"), ("{A}Ok", "{A}Ok"), ("{A}Err", "{A}Err")]),
    (KT, "class {A} {\n  companion object { fun create(): {A} = {A}() }\n}\n",
     [("{A}.create", "create")], [("{A}", "{A}")]),
    (KT, "suspend fun {a}Load(): Int = 1\n",
     [("{a}Load", "{a}Load")], []),
    (KT, "fun {a}Outer(): Int {\n  fun inner{A}(): Int = 1\n  return inner{A}()\n}\n",
     [("{a}Outer", "{a}Outer"), ("inner{A}", "inner{A}")], []),
    (KT, "class {A}(val name: String) {\n  fun greet(): String = \"hi $name\"\n}\n",
     [("{A}.greet", "greet")], [("{A}", "{A}")]),
    (KT, "enum class {A}Kind { ONE, TWO }\nfun {a}Val(k: {A}Kind): Int = when(k) { {A}Kind.ONE -> 1 else -> 2 }\n",
     [("{a}Val", "{a}Val")], [("{A}Kind", "{A}Kind")]),
    (KT, "class {A} {\n  val quote = '\"'\n  fun after(): Char = quote\n}\n",
     [("{A}.after", "after")], [("{A}", "{A}")]),
]

CS = ".cs"
CSHARP_CASES = [
    (CS, "class {A} {\n  int Run() { return Finish(); }\n  int Finish() { return 1; }\n}\n",
     [("{A}.Run", "Run"), ("{A}.Finish", "Finish")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  string Text() { return @\"class Ghost{A} { void Ghost() {} }\"; }\n}\n",
     [("{A}.Text", "Text")], [("{A}", "{A}")]),
    (CS, "interface {A}Service { int Act(); }\nclass {A}Impl : {A}Service { public int Act() { return 1; } }\n",
     [("{A}Impl.Act", "Act")], [("{A}Service", "{A}Service"), ("{A}Impl", "{A}Impl")]),
    (CS, "class {A} {\n  static T Pick<T>(T v) { return v; }\n}\n",
     [("{A}.Pick", "Pick")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  string Msg() { return $\"value={Helper{A}()}\"; }\n  int Helper{A}() { return 1; }\n}\n",
     [("{A}.Msg", "Msg"), ("{A}.Helper{A}", "Helper{A}")], [("{A}", "{A}")]),
    (CS, "record {A}Point(int X, int Y);\nclass {A}Use { int Sum({A}Point p) { return p.X + p.Y; } }\n",
     [("{A}Use.Sum", "Sum")], [("{A}Point", "{A}Point"), ("{A}Use", "{A}Use")]),
    (CS, "// class Ghost{A} {}\nclass {A} { void Real() {} }\n",
     [("{A}.Real", "Real")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  async System.Threading.Tasks.Task<int> LoadAsync() { return 1; }\n}\n",
     [("{A}.LoadAsync", "LoadAsync")], [("{A}", "{A}")]),
    (CS, "enum {A}Kind { One, Two }\nclass {A}Use2 { int Val({A}Kind k) { return 1; } }\n",
     [("{A}Use2.Val", "Val")], [("{A}Kind", "{A}Kind"), ("{A}Use2", "{A}Use2")]),
    (CS, "class {A} {\n  char Quote = '\"';\n  void After() {}\n}\n",
     [("{A}.After", "After")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  int Compute() { System.Func<int> f = () => 1; return f(); }\n}\n",
     [("{A}.Compute", "Compute")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  public int Size { get; } = 1;\n  void Use() { var _ = Size; }\n}\n",
     [("{A}.Use", "Use")], [("{A}", "{A}")]),
    (CS, "static class {A}Util { public static int Twice(int x) { return x * 2; } }\n",
     [("{A}Util.Twice", "Twice")], [("{A}Util", "{A}Util")]),
    (CS, "class {A} {\n  string Verbatim() { return @\"he said \"\"hi\"\" {A}\"; }\n}\n",
     [("{A}.Verbatim", "Verbatim")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  void Outer() { Local(); void Local() {} }\n}\n",
     [("{A}.Outer", "Outer"), ("{A}.Local", "Local")], [("{A}", "{A}")]),
    (CS, "namespace Ns{A} { public class {A} { public void Run() {} } }\n",
     [("{A}.Run", "Run")], [("{A}", "{A}")]),
    (CS, "class {A} {\n  void Multi() { try { Act(); } catch (System.Exception) { throw; } }\n  void Act() {}\n}\n",
     [("{A}.Multi", "Multi"), ("{A}.Act", "Act")], [("{A}", "{A}")]),
]

CPP = ".cpp"
CPP_CASES = [
    (CPP, "int {a}_first();\nint {a}_first() { return {a}_second(); }\nint {a}_second() { return 1; }\n",
     [("{a}_first", "{a}_first"), ("{a}_second", "{a}_second")], []),
    (CPP, "class {A} {\npublic:\n  int run() { return finish(); }\n  int finish() { return 1; }\n};\n",
     [("{A}.run", "run"), ("{A}.finish", "finish")], [("{A}", "{A}")]),
    (CPP, "template <typename T>\nT {a}_pick(T v) { return v; }\n",
     [("{a}_pick", "{a}_pick")], []),
    (CPP, "const char* s = R\"(class Ghost{A} { void ghost() {} } )\";\nint {a}_after() { return 1; }\n",
     [("{a}_after", "{a}_after")], []),
    (CPP, "char q = '\"';\nint {a}_after_char() { return 1; }\n",
     [("{a}_after_char", "{a}_after_char")], []),
    (CPP, "namespace {a}_ns {\nint inside() { return 1; }\n}\n",
     [("{a}_ns.inside", "inside")], []),
    (CPP, "// int ghost_{a}() {}\nint {a}_real() { return 1; }\n",
     [("{a}_real", "{a}_real")], []),
    (CPP, "class {A} {\npublic:\n  int compute() { auto f = []() { return 1; }; return f(); }\n};\n",
     [("{A}.compute", "compute")], [("{A}", "{A}")]),
    (CPP, "struct {A}Point { int x; int y; };\nint {a}_sum({A}Point p) { return p.x + p.y; }\n",
     [("{a}_sum", "{a}_sum")], [("{A}Point", "{A}Point")]),
    (CPP, "class {A} {\npublic:\n  {A}();\n  ~{A}();\n  void run();\n};\n{A}::{A}() {}\n{A}::~{A}() {}\nvoid {A}::run() {}\n",
     [("{A}", "{A}"), ("{A}.run", "run")], [("{A}", "{A}")]),
    (CPP, "template <class T>\nclass {A}Box {\npublic:\n  T get() { return v; }\n  T v;\n};\n",
     [("{A}Box.get", "get")], [("{A}Box", "{A}Box")]),
    (CPP, "int {a}_digit() { return 1'000; }\n",
     [("{a}_digit", "{a}_digit")], []),
    (CPP, "enum class {A}Kind { One, Two };\nint {a}_val({A}Kind k) { return 1; }\n",
     [("{a}_val", "{a}_val")], [("{A}Kind", "{A}Kind")]),
    (CPP, "class {A} {\npublic:\n  virtual int act() = 0;\n};\nclass {A}Impl : public {A} {\npublic:\n  int act() override { return 1; }\n};\n",
     [("{A}Impl.act", "act")], [("{A}", "{A}"), ("{A}Impl", "{A}Impl")]),
    (CPP, "int {a}_outer() {\n  auto inner = []() { return 1; };\n  return inner();\n}\n",
     [("{a}_outer", "{a}_outer")], []),
    (CPP, "static int {a}_static_fn() { return 1; }\ninline int {a}_inline_fn() { return 2; }\n",
     [("{a}_static_fn", "{a}_static_fn"), ("{a}_inline_fn", "{a}_inline_fn")], []),
    (CPP, "class {A} {\npublic:\n  int get() const { return v_; }\nprivate:\n  int v_ = 0;\n};\n",
     [("{A}.get", "get")], [("{A}", "{A}")]),
]

LANGS = {
    "python": PYTHON_CASES,
    "typescript": TYPESCRIPT_CASES,
    "go": GO_CASES,
    "rust": RUST_CASES,
    "java": JAVA_CASES,
    "kotlin": KOTLIN_CASES,
    "csharp": CSHARP_CASES,
    "cpp": CPP_CASES,
}


def fill(template: str, a_name: str, a_lower: str) -> str:
    return template.replace("{A}", a_name).replace("{a}", a_lower)


def main() -> int:
    labels: dict[str, dict] = {}
    for lang, cases in LANGS.items():
        lang_dir = OUT / lang
        lang_dir.mkdir(parents=True, exist_ok=True)
        for ci, (ext, source, funcs, classes) in enumerate(cases):
            for vi, (a_name, a_lower) in enumerate(VARIANTS):
                fname = f"case{ci:02d}_{a_lower}{ext}"
                (lang_dir / fname).write_text(fill(source, a_name, a_lower), encoding="utf-8")
                rel = f"{lang}/{fname}"
                labels[rel] = {
                    "language": lang,
                    "functions": [
                        {"qualname": fill(q, a_name, a_lower), "leaf": fill(lf, a_name, a_lower)}
                        for q, lf in funcs
                    ],
                    "classes": [
                        {"qualname": fill(q, a_name, a_lower), "leaf": fill(lf, a_name, a_lower)}
                        for q, lf in classes
                    ],
                }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "labels.json").write_text(json.dumps(labels, indent=2, sort_keys=True), encoding="utf-8")
    print(f"wrote {len(labels)} files under {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
