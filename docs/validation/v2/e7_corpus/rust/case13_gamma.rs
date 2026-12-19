pub enum GammaKind { One, Two }
pub fn gamma_kind(k: GammaKind) -> i32 { match k { GammaKind::One => 1, _ => 2 } }
