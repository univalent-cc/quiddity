// `encode_as = set` applies only to sequences and sets: an `Option` or a
// `Result` can be iterated too, but would be written as a set of zero or
// one value.
use quiddity::Quiddity;

#[derive(Quiddity)]
struct Book {
    #[quiddity(encode_as = set)]
    genres: Option<Vec<String>>,
    #[quiddity(encode_as = set)]
    isbn: Result<String, String>,
}

fn main() {}
