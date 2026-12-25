//! HTML escaping, independent of Python.
//!
//! The five escaped characters are `&`, `<`, `>`, `"` and `'`. Everything else,
//! including NUL, is copied unchanged, and existing entities are not detected
//! (`&amp;` becomes `&amp;amp;`).
//!
//! Text is a slice with one element per character: `u8`, `u16` or `u32`, the
//! three widths in which CPython stores strings. Elements need not be valid
//! Unicode characters, so lone surrogates are copied like anything else.
//!
//! Escaping takes two O(n) passes, like the C implementation. [`extra_len`]
//! computes how much longer the output is, the caller allocates it, and
//! [`escape_into`] fills it. Nothing in this file allocates.

use std::mem::MaybeUninit;

/// One stored character.
pub trait Unit: Copy + From<u8> + Into<u32> {}

impl Unit for u8 {}
impl Unit for u16 {}
impl Unit for u32 {}

/// How many characters longer than the input the escaped output is.
///
/// This is zero if and only if nothing needs escaping.
///
/// The additions saturate instead of wrapping around. No allocation can be that
/// large, so the caller's attempt to make one fails.
pub fn extra_len<T: Unit>(input: &[T]) -> usize {
    // Each replacement takes the place of one character.
    specials(input).fold(0usize, |total, (_, replacement)| {
        total.saturating_add(replacement.len() - 1)
    })
}

/// Writes the escaped input to the start of `output`.
///
/// Returns the number of characters written. They are the first ones of
/// `output`, without gaps, so all of `output` is initialised if and only if the
/// result is `output.len()`.
///
/// # Panics
///
/// If `output` is shorter than `input.len() + extra_len(input)`.
pub fn escape_into<T: Unit>(input: &[T], output: &mut [MaybeUninit<T>]) -> usize {
    let mut written = 0;
    let mut copied = 0;
    for (index, replacement) in specials(input) {
        written += copy(&input[copied..index], &mut output[written..]);
        let target = &mut output[written..][..replacement.len()];
        for (slot, &byte) in target.iter_mut().zip(replacement) {
            slot.write(T::from(byte));
        }
        written += replacement.len();
        copied = index + 1;
    }
    written + copy(&input[copied..], &mut output[written..])
}

/// Copies all of `from` to the start of `to` and returns its length.
fn copy<T: Copy>(from: &[T], to: &mut [MaybeUninit<T>]) -> usize {
    to[..from.len()].write_copy_of_slice(from);
    from.len()
}

fn replacement<T: Unit>(unit: T) -> Option<&'static [u8]> {
    const AMP: u32 = b'&' as u32;
    const LT: u32 = b'<' as u32;
    const GT: u32 = b'>' as u32;
    const DOUBLE_QUOTE: u32 = b'"' as u32;
    const SINGLE_QUOTE: u32 = b'\'' as u32;

    match unit.into() {
        AMP => Some(b"&amp;"),
        LT => Some(b"&lt;"),
        GT => Some(b"&gt;"),
        DOUBLE_QUOTE => Some(b"&#34;"),
        SINGLE_QUOTE => Some(b"&#39;"),
        _ => None,
    }
}

/// The position and replacement of every character that needs escaping.
fn specials<T: Unit>(input: &[T]) -> impl Iterator<Item = (usize, &'static [u8])> {
    input
        .iter()
        .enumerate()
        .filter_map(|(index, &unit)| Some((index, replacement(unit)?)))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Escapes into a buffer of exactly the computed size.
    fn escape<T: Unit>(input: &[T]) -> Vec<T> {
        let len = input.len() + extra_len(input);
        let mut output = Vec::with_capacity(len);
        let written = escape_into(input, &mut output.spare_capacity_mut()[..len]);
        assert_eq!(written, len);
        // SAFETY: `escape_into` has initialised the first `written` elements.
        unsafe { output.set_len(written) };
        output
    }

    /// Checks every width that can hold the text.
    fn check(input: &str, expected: &str) {
        fn check_width<T: Unit + PartialEq + std::fmt::Debug>(
            input: &str,
            expected: &str,
            convert: impl Fn(char) -> Option<T>,
        ) {
            let Some(input) = input.chars().map(&convert).collect::<Option<Vec<T>>>() else {
                return;
            };
            let expected: Vec<T> = expected.chars().map(|c| convert(c).unwrap()).collect();
            assert_eq!(escape(&input), expected);
            assert_eq!(extra_len(&input) == 0, input == expected);
        }

        check_width(input, expected, |c| u8::try_from(u32::from(c)).ok());
        check_width(input, expected, |c| u16::try_from(u32::from(c)).ok());
        check_width(input, expected, |c| Some(u32::from(c)));
    }

    fn check_unchanged(input: &str) {
        check(input, input);
    }

    #[test]
    fn empty() {
        check_unchanged("");
    }

    #[test]
    fn no_specials() {
        check_unchanged("Hello, World! 123 #;=/`");
    }

    #[test]
    fn each_special_alone() {
        check("&", "&amp;");
        check("<", "&lt;");
        check(">", "&gt;");
        check("\"", "&#34;");
        check("'", "&#39;");
    }

    #[test]
    fn consecutive_specials() {
        check("&<>\"'", "&amp;&lt;&gt;&#34;&#39;");
        check("<<<<", "&lt;&lt;&lt;&lt;");
    }

    #[test]
    fn specials_at_start_middle_and_end() {
        check("<abc", "&lt;abc");
        check("ab<cd", "ab&lt;cd");
        check("abc<", "abc&lt;");
        check(
            "<a href='x'>y & \"z\"</a>",
            "&lt;a href=&#39;x&#39;&gt;y &amp; &#34;z&#34;&lt;/a&gt;",
        );
    }

    #[test]
    fn already_escaped_input_is_escaped_again() {
        check("&amp;&lt;&#34;", "&amp;amp;&amp;lt;&amp;#34;");
    }

    #[test]
    fn non_ascii_text() {
        for text in ["Grüße, Österreich", "Привет мир", "漢字かな한글", "🦀👩‍👩‍👧"]
        {
            check_unchanged(text);
            check(
                &format!("<{text}&{text}>"),
                &format!("&lt;{text}&amp;{text}&gt;"),
            );
        }
    }

    #[test]
    fn embedded_nul() {
        check_unchanged("a\0b");
        check("\0<\0>\0", "\0&lt;\0&gt;\0");
    }

    #[test]
    fn surrogates_are_copied() {
        assert_eq!(extra_len(&[0xD83Du16, 0xDE00, 0xDFFF]), 0);
        assert_eq!(
            escape(&[0xD83Du16, 0xDE00, 0x3C]),
            [0xD83D, 0xDE00, 0x26, 0x6C, 0x74, 0x3B]
        );
        assert_eq!(
            escape(&[0xD800u32, 0x1F980, 0x3C]),
            [0xD800, 0x1F980, 0x26, 0x6C, 0x74, 0x3B]
        );
    }

    /// Only the whole value counts, not its low byte: U+013C is not `<`.
    #[test]
    fn wide_characters_are_not_mistaken_for_specials() {
        for special in *b"&<>\"'" {
            for high in 1..=0xFF {
                let unit = high << 8 | u16::from(special);
                assert_eq!(extra_len(&[unit]), 0);
                assert_eq!(extra_len(&[u32::from(unit)]), 0);
                assert_eq!(extra_len(&[u32::from(high) << 16 | u32::from(special)]), 0);
            }
        }
    }

    // Miri interprets the code and needs minutes for these sizes.
    #[test]
    #[cfg_attr(miri, ignore)]
    fn large_strings() {
        check_unchanged(&"abcdé".repeat(200_000));
        check(&"a<é".repeat(200_000), &"a&lt;é".repeat(200_000));
        check(&"\"".repeat(1_000_000), &"&#34;".repeat(1_000_000));
    }

    #[test]
    fn longer_output_is_filled_from_the_start() {
        let mut output = [MaybeUninit::new(b'.'); 8];
        assert_eq!(escape_into(b"a<b", &mut output), 6);
        // SAFETY: the array was created initialised.
        let output = output.map(|unit| unsafe { unit.assume_init() });
        assert_eq!(&output, b"a&lt;b..");
    }

    #[test]
    fn too_short_output_panics() {
        for input in ["<", "<a", "a<", "abc"] {
            let input = input.as_bytes();
            let len = input.len() + extra_len(input);
            for short in 0..len {
                let result = std::panic::catch_unwind(|| {
                    escape_into(input, &mut vec![MaybeUninit::uninit(); short])
                });
                assert!(result.is_err());
            }
        }
    }

    #[test]
    fn matches_naive_model_on_pseudo_random_input() {
        const ALPHABET: [char; 14] = [
            '&',
            '<',
            '>',
            '"',
            '\'',
            'a',
            ' ',
            ';',
            '\0',
            'ß',
            'Я',
            '中',
            '🦀',
            '\u{10FFFF}',
        ];
        // A linear congruential generator with a fixed seed, so failures repeat.
        let mut state: u64 = 0x5EED;
        let mut next = |bound: usize| {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            // The high bits are the most random ones.
            (state >> 33) as usize % bound
        };

        for _ in 0..if cfg!(miri) { 200 } else { 20_000 } {
            // Using only a part of the alphabet in some rounds gives all-special
            // and special-free inputs, and inputs that fit the narrower widths.
            let (low, high) = match next(6) {
                0 => (0, 5),
                1 => (5, ALPHABET.len()),
                2 => (0, 10),
                3 => (0, 12),
                _ => (0, ALPHABET.len()),
            };
            let input: String = (0..next(64))
                .map(|_| ALPHABET[low + next(high - low)])
                .collect();
            let expected: String = input
                .chars()
                .map(|c| match c {
                    '&' => "&amp;".to_string(),
                    '<' => "&lt;".to_string(),
                    '>' => "&gt;".to_string(),
                    '"' => "&#34;".to_string(),
                    '\'' => "&#39;".to_string(),
                    other => other.to_string(),
                })
                .collect();
            check(&input, &expected);
        }
    }
}
