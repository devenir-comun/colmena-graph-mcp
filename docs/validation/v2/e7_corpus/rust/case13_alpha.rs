pub enum AlphaKind { One, Two }
pub fn alpha_kind(k: AlphaKind) -> i32 { match k { AlphaKind::One => 1, _ => 2 } }
