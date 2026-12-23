//! HTML escaping, independent of Python.
//!
//! The five escaped characters are `&`, `<`, `>`, `"` and `'`. Everything else,
//! including NUL, is copied unchanged, and existing entities are not detected
//! (`&amp;` becomes `&amp;amp;`).
//!
//! The input is scanned byte by byte. This is safe for UTF-8 (and for Python's
//! "surrogatepass" bytes) because all five characters are ASCII, and an ASCII
//! byte never appears inside a multibyte sequence.
//!
//! The results are [`Cow`] ("clone on write"), which is either a borrow of the
//! input or a newly allocated value. `Cow::Borrowed` is returned if and only if
//! nothing needed escaping. Callers can rely on that to reuse the original
//! object, and the common "nothing to do" case allocates nothing.
//!
//! Like the C implementation, both functions make two O(n) passes: one to
//! compute the exact output size, one to write it.
//!
//! Both return an error if memory for the output cannot be allocated. The usual
//! `with_capacity` would abort the whole process instead, which is not
//! acceptable for a library loaded into someone else's Python interpreter.

use std::borrow::Cow;
use std::collections::TryReserveError;

/// Escapes a string.
pub fn escape(input: &str) -> Result<Cow<'_, str>, TryReserveError> {
    let Some(len) = escaped_len(input.as_bytes()) else {
        return Ok(Cow::Borrowed(input));
    };
    let mut output = String::new();
    output.try_reserve_exact(len)?;
    let mut copied = 0;
    for (index, replacement) in specials(input.as_bytes()) {
        // Both ends of this slice are next to an ASCII byte or at an end of the
        // string, so they are always `char` boundaries.
        output.push_str(&input[copied..index]);
        output.push_str(replacement);
        copied = index + 1;
    }
    output.push_str(&input[copied..]);
    Ok(Cow::Owned(output))
}

/// Escapes bytes that need not be valid UTF-8.
///
/// A Python `str` may contain lone surrogates, which a Rust `str` cannot hold.
/// Encoded with "surrogatepass" they arrive here as 3-byte sequences, which are
/// preserved like any other non-special bytes.
pub fn escape_bytes(input: &[u8]) -> Result<Cow<'_, [u8]>, TryReserveError> {
    let Some(len) = escaped_len(input) else {
        return Ok(Cow::Borrowed(input));
    };
    let mut output = Vec::new();
    output.try_reserve_exact(len)?;
    let mut copied = 0;
    for (index, replacement) in specials(input) {
        output.extend_from_slice(&input[copied..index]);
        output.extend_from_slice(replacement.as_bytes());
        copied = index + 1;
    }
    output.extend_from_slice(&input[copied..]);
    Ok(Cow::Owned(output))
}

fn replacement(byte: u8) -> Option<&'static str> {
    match byte {
        b'&' => Some("&amp;"),
        b'<' => Some("&lt;"),
        b'>' => Some("&gt;"),
        b'"' => Some("&#34;"),
        b'\'' => Some("&#39;"),
        _ => None,
    }
}

/// The position and replacement of every byte that needs escaping.
fn specials(input: &[u8]) -> impl Iterator<Item = (usize, &'static str)> {
    input
        .iter()
        .enumerate()
        .filter_map(|(index, &byte)| Some((index, replacement(byte)?)))
}

/// The exact length of the escaped output, or `None` if nothing needs escaping.
///
/// Knowing the length up front means one allocation and no regrowth.
///
/// The additions saturate instead of wrapping around. No allocation can be
/// `usize::MAX` bytes long, so a saturated length makes the reservation fail.
fn escaped_len(input: &[u8]) -> Option<usize> {
    // Each replacement takes the place of one byte.
    let extra = specials(input).fold(0usize, |total, (_, replacement)| {
        total.saturating_add(replacement.len() - 1)
    });
    (extra != 0).then(|| input.len().saturating_add(extra))
}

#[cfg(test)]
mod tests {
    use super::*;

    // These take precedence over the glob import above, so the tests below can
    // ignore allocation failure.
    fn escape(input: &str) -> Cow<'_, str> {
        super::escape(input).unwrap()
    }

    fn escape_bytes(input: &[u8]) -> Cow<'_, [u8]> {
        super::escape_bytes(input).unwrap()
    }

    /// Checks both functions against the expected output.
    fn check(input: &str, expected: &str) {
        let text = escape(input);
        let bytes = escape_bytes(input.as_bytes());
        assert_eq!(text, expected);
        assert_eq!(bytes, expected.as_bytes());

        let unchanged = input == expected;
        assert_eq!(matches!(text, Cow::Borrowed(_)), unchanged);
        assert_eq!(matches!(bytes, Cow::Borrowed(_)), unchanged);
    }

    fn assert_borrowed(input: &str) {
        match escape(input) {
            Cow::Borrowed(output) => assert!(std::ptr::eq(output, input)),
            Cow::Owned(_) => panic!("escape allocated"),
        }
        match escape_bytes(input.as_bytes()) {
            Cow::Borrowed(output) => assert!(std::ptr::eq(output, input.as_bytes())),
            Cow::Owned(_) => panic!("escape_bytes allocated"),
        }
    }

    #[test]
    fn empty() {
        assert_borrowed("");
    }

    #[test]
    fn no_specials_borrows_the_input() {
        assert_borrowed("Hello, World! 123 #;=/`");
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
            assert_borrowed(text);
            check(
                &format!("<{text}&{text}>"),
                &format!("&lt;{text}&amp;{text}&gt;"),
            );
        }
    }

    #[test]
    fn embedded_nul() {
        assert_borrowed("a\0b");
        check("\0<\0>\0", "\0&lt;\0&gt;\0");
    }

    #[test]
    fn large_strings() {
        assert_borrowed(&"abcdé".repeat(200_000));
        check(&"a<é".repeat(200_000), &"a&lt;é".repeat(200_000));
        check(&"\"".repeat(1_000_000), &"&#34;".repeat(1_000_000));
    }

    #[test]
    fn allocation_is_exact() {
        for input in ["<", "a & b", "'\"<>&", "é<漢>🦀"] {
            let Cow::Owned(text) = escape(input) else {
                panic!("expected an owned string");
            };
            assert_eq!(text.capacity(), text.len());

            let Cow::Owned(bytes) = escape_bytes(input.as_bytes()) else {
                panic!("expected an owned vector");
            };
            assert_eq!(bytes.capacity(), bytes.len());
        }
    }

    #[test]
    fn surrogate_bytes_are_preserved() {
        // U+D800 and U+DFFF encoded with "surrogatepass".
        let unchanged: &[u8] = b"a\xed\xa0\x80\xed\xbf\xbfb";
        assert!(matches!(
            escape_bytes(unchanged),
            Cow::Borrowed(output) if std::ptr::eq(output, unchanged)
        ));
        assert_eq!(escape_bytes(b"\xed\xa0\x80<").as_ref(), b"\xed\xa0\x80&lt;");
        assert_eq!(
            escape_bytes(b"&\xed\xbf\xbf'").as_ref(),
            b"&amp;\xed\xbf\xbf&#39;"
        );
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

        for _ in 0..20_000 {
            // Using only a prefix or suffix of the alphabet in some rounds
            // gives both all-special and special-free inputs.
            let (low, high) = match next(4) {
                0 => (0, 5),
                1 => (5, ALPHABET.len()),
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
