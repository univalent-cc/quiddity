defmodule Quiddity.IdentityTest do
  use ExUnit.Case, async: true

  alias Quiddity.Identity
  import Quiddity.Identity, only: [field: 2]

  test "the README's example" do
    {:ok, identity} =
      Identity.from_json(%{
        "root" => %{
          "object" => %{
            "fields" => %{
              "title" => %{"kind" => "string"},
              "pages" => %{"kind" => "integer"},
              "published" => %{"kind" => %{"instant" => %{}}}
            }
          }
        }
      })

    a =
      Quiddity.digest!(
        %{
          "title" => "Moby Dick",
          "pages" => 635,
          "published" => "1851-10-18T00:00:00Z",
          "shelf" => "B4"
        },
        identity
      )

    b =
      Quiddity.digest!(
        %{"title" => "Moby Dick", "pages" => "635", "published" => "1851-10-18T01:00:00+01:00"},
        identity
      )

    assert a == b

    assert {:error, %Quiddity.Error{path: "$.title"}} =
             Quiddity.digest(
               %{"title" => 5, "pages" => 635, "published" => "1851-10-18T00:00:00Z"},
               identity
             )
  end

  defp row do
    {:object, label: :string, value: :number} |> Identity.new!() |> Identity.named("Row")
  end

  defp question do
    shape =
      {:tagged,
       [
         Empty: nil,
         Rect: {:object, w: :integer, h: :integer}
       ], style: :internal, tag: "type"}

    {:object,
     brief: :string,
     note: field(:string, optional: true),
     tags: field({:set, :string}, omit_empty: true),
     rows: {:list, row()},
     best: field(row(), optional: true),
     parent: field(:recursive, optional: true),
     kind: field(:string, rename: "type"),
     shape: shape}
    |> Identity.new!(domain: "example.question")
    |> Identity.named("Question")
  end

  test "a composed identity matches its JSON form" do
    q = question()
    doc = Identity.to_json(q)
    assert doc["root"] == %{"ref" => "Question"}
    assert Map.keys(doc["definitions"]) == ["Question", "Row"]
    fields = doc["definitions"]["Question"]["object"]["fields"]
    assert fields["rows"]["kind"] == %{"list" => %{"ref" => "Row"}}
    assert fields["parent"]["kind"] == %{"union" => ["null", %{"ref" => "Question"}]}
    assert fields["tags"]["omit"] == ["empty", "none"]

    {:ok, loaded} = Identity.from_json(doc)
    assert loaded == q
    assert Quiddity.digest!(loaded) == Quiddity.digest!(q)

    {:ok, from_text} = doc |> JSON.encode!() |> Identity.from_json()
    assert from_text == q

    value = %{
      brief: "b",
      rows: [%{label: "x", value: 1}],
      kind: "q",
      shape: %{type: "Rect", w: 1, h: 2},
      parent: %{brief: "p", rows: [], kind: "q", shape: %{type: "Empty"}}
    }

    assert Quiddity.digest!(value, q) == Quiddity.digest!(value, loaded)
  end

  test "an optional field whose kind already accepts null is not wrapped again" do
    # A nested identity whose root, through a ref, is null or an integer: a
    # union of null with it would have two alternatives that accept null
    # (spec 5.7).
    maybe =
      Identity.from_json!(
        ~s({"root": {"ref": "N"}, "definitions": {"N": {"union": ["null", "integer"]}}})
      )

    assert {:ok, id} =
             Identity.new({:object, [{"n", Identity.field(maybe, optional: true, quantize: 10)}]})

    assert Quiddity.digest!(%{"n" => 17}, id) == Quiddity.digest!(%{"n" => 10}, id)
    assert Quiddity.digest!(%{}, id) == Quiddity.digest!(%{"n" => nil}, id)

    assert {:ok, _} =
             Identity.new({:object, [{"a", Identity.field(Identity.new!(:any), optional: true)}]})
  end

  test "definitions as identities" do
    q = question()
    assert Identity.definition(q, "Row") == row()
    assert Identity.name(Identity.definition(q, "Row")) == "Row"
    assert Identity.definition(q, "Missing") == nil
  end

  test "different identities with one name are both kept" do
    other = {:object, id: :integer} |> Identity.new!() |> Identity.named("Row")
    id = Identity.new!({:object, a: row(), b: other})
    assert Map.keys(Identity.to_json(id)["definitions"]) == ["Row", "Row_2"]
  end

  test "names are in the JSON form, and renaming renames references" do
    doc = Identity.to_json(row())
    assert doc["root"] == %{"ref" => "Row"}
    {:ok, back} = Identity.from_json(doc)
    assert Identity.name(back) == "Row"

    renamed = Identity.named(question(), "Query")
    doc = Identity.to_json(renamed)
    assert doc["root"] == %{"ref" => "Query"}
    parent = doc["definitions"]["Query"]["object"]["fields"]["parent"]
    assert parent["kind"] == %{"union" => ["null", %{"ref" => "Query"}]}
    refute Quiddity.digest!(renamed) == Quiddity.digest!(question())
  end

  test "unnamed identities are written in place" do
    point = Identity.new!({:object, x: :integer})
    id = Identity.new!({:list, point})

    assert Identity.to_json(id)["root"] == %{
             "list" => %{"object" => %{"fields" => %{"x" => %{"kind" => "integer"}}}}
           }
  end

  test "changing fields" do
    q = question()
    {:ok, q2} = Identity.remove_field_in(q, "Question", "rows")
    assert Map.has_key?(Identity.to_json(q2)["definitions"], "Row")
    {:ok, q2} = Identity.remove_field_in(q2, "Question", "best")
    refute Map.has_key?(Identity.to_json(q2)["definitions"] || %{}, "Row")
    {:ok, q2} = Identity.set_field_in(q2, "Question", "rows", {:list, row()})
    assert Map.has_key?(Identity.to_json(q2)["definitions"], "Row")

    node = {:object, value: :integer} |> Identity.new!() |> Identity.named("Node")
    {:ok, node} = Identity.set_field(node, :children, {:list, :recursive})
    assert Identity.to_json(node)["root"] == %{"ref" => "Node"}
    tree = %{value: 1, children: [%{value: 2, children: []}]}
    assert {:ok, _} = Quiddity.digest(tree, node)

    plain = Identity.new!({:object, value: :integer})
    {:ok, recursive} = Identity.set_field(plain, :next, field(:recursive, optional: true))
    assert Identity.name(recursive) == "_self"
  end

  test "a change that would be invalid changes nothing" do
    q = question()

    assert {:error, %Quiddity.InvalidIdentity{}} =
             Identity.set_field_in(q, "Question", "bad", {:union, [:integer, :number]})

    assert {:error, _} =
             Identity.set_field_in(q, "Question", "other", field(:string, rename: "brief"))

    assert {:error, _} = Identity.set_field_in(q, "Missing", "x", :string)
    assert {:error, _} = Identity.set_domain(q, "")
    assert {:ok, without} = Identity.set_domain(q, nil)
    assert Identity.domain(without) == nil
  end

  test "constructors check what they build" do
    assert {:error, _} = Identity.new({:union, [:integer, :number]})
    assert {:error, _} = Identity.new({:union, []})
    assert {:error, _} = Identity.new({:tuple, []})
    assert {:error, _} = Identity.new({:map, {:list, :string}, :any})
    assert {:error, _} = Identity.new({:object, [a: :string, a: :integer]})

    assert {:error, _} =
             Identity.new({:object, [a: field(:string, optional: true)], as_list: true})

    assert {:error, _} = Identity.new({:tagged, [A: :string], style: :internal, tag: "t"})

    assert {:error, _} =
             Identity.new({:tagged, [A: nil], style: :adjacent, tag: "t", content: "t"})

    assert {:error, _} = Identity.new(:recursive)
    assert {:error, _} = Identity.new(:colour)
    assert {:ok, _} = Identity.new({:union, [:null, :string]})
  end

  test "tagged unions by discriminant" do
    level =
      Identity.new!(
        {:tagged,
         [
           Low: Identity.variant(nil, discriminant: 0),
           High: Identity.variant(nil, discriminant: 1)
         ], encode_as: :int}
      )

    assert Quiddity.digest!("High", level) == Quiddity.digest!(1, Identity.new!(:integer))
  end

  test "quantization" do
    reading =
      Identity.new!(
        {:object,
         price: field(:number, decimals: 2),
         count: field(:integer, quantize: 100),
         at: field(:instant, quantize: 1_000_000_000)}
      )

    a = Quiddity.digest!(%{price: 12.989, count: 149, at: "2024-01-01T00:00:00.75Z"}, reading)
    b = Quiddity.digest!(%{price: 12.98, count: 100, at: ~U[2024-01-01 00:00:00Z]}, reading)
    assert a == b
    refute a == Quiddity.digest!(%{price: 12.98, count: 99, at: "2024-01-01T00:00:00Z"}, reading)
  end

  test "an identity encodes to JSON as its JSON form" do
    q = question()
    assert JSON.decode!(JSON.encode!(q)) == JSON.decode!(JSON.encode!(Identity.to_json(q)))
    assert Jason.decode!(Jason.encode!(q)) == JSON.decode!(JSON.encode!(Identity.to_json(q)))
  end

  test "JSON with repeated member names, or that is not JSON, is an error" do
    assert {:error, %Quiddity.InvalidIdentity{message: message}} =
             Identity.from_json(~s({"root": "string", "root": "integer"}))

    assert message =~ "repeated"
    assert {:error, _} = Identity.from_json("{")

    assert_raise Quiddity.InvalidIdentity, fn ->
      Identity.from_json!(~s({"quiddity": 1, "root": "string"}))
    end

    assert_raise Quiddity.InvalidIdentity, ~r/quantize/, fn ->
      Identity.from_json!(
        ~s({"root": {"object": {"fields": {"n": {"kind": "integer", "quantize": 5.0}}}}})
      )
    end
  end

  # The Rust crate's examples/dynamic_identity.rs builds the same identity
  # and prints these digests.
  test "agrees with the Rust crate" do
    author =
      {:object, name: :string, born: :integer}
      |> Identity.new!()
      |> Identity.named("Author")

    format =
      {:tagged, [Ebook: nil, Print: {:object, volumes: :integer}], style: :internal, tag: "type"}

    book =
      {:object,
       title: :string,
       authors: {:list, author},
       pages: :integer,
       format: format,
       subtitle: field(:string, optional: true),
       genres: field({:set, :string}, omit_empty: true),
       cataloguedAt: field(:instant, rename: "catalogued_at", quantize: 1_000_000_000),
       follows: field(:recursive, optional: true)}
      |> Identity.new!(domain: "example.book")
      |> Identity.named("Book")

    value = %{
      "title" => "Moby Dick",
      "authors" => [%{"name" => "Herman Melville", "born" => 1819}],
      "pages" => 635,
      "format" => %{"type" => "Print", "volumes" => 3},
      "genres" => ["novel", "adventure"],
      "cataloguedAt" => "2026-10-14T09:30:00.250Z",
      "last_opened" => "2026-10-16T21:05:00Z"
    }

    assert to_string(Quiddity.digest!(value, book)) ==
             "sha256:584c65aec251868bb8f1c45ed30a700c00746d0bdc5b03e4d2a09d17b587644b"

    typee = %{value | "title" => "Typee", "pages" => 298}

    assert to_string(Quiddity.digest!(Map.put(value, "follows", typee), book)) ==
             "sha256:17cf4fcd87890e6a791e6bfd7715c322f70c11b513461d995808a763a762cf66"

    {:ok, book} = Identity.remove_field_in(book, "Book", "pages")

    assert to_string(Quiddity.digest!(value, book)) ==
             "sha256:2360a4fd061a55030437956ad72b5bcfec71e9626e2f1fec738d0701710e578d"

    assert to_string(Quiddity.digest!(book)) ==
             "sha256:6d9061e8728bfdb97ba98d9de64cfda2191ef5c9a3ba7b8315244ce42df0a966"
  end

  test "a member given twice keeps both values, except where one value is needed" do
    # :a and "a" are both the member "a".
    twice = %{:a => 1, "a" => 2, "b" => 3}
    both = Quiddity.digest!(twice)
    assert Quiddity.digest!(twice, Identity.new!(:any)) == both
    assert Quiddity.digest!(twice, Identity.new!({:object, a: :integer, b: :integer})) == both

    # A member the identity does not read is left out, repeated or not.
    b_only = Identity.new!({:object, b: :integer})
    assert Quiddity.digest!(twice, b_only) == Quiddity.digest!(%{"b" => 3}, b_only)

    as_list = Identity.new!({:object, [a: :integer, b: :integer], as_list: true})

    assert {:error, %Quiddity.Error{path: "$.a", message: message}} =
             Quiddity.digest(twice, as_list)

    assert message =~ "more than once"

    tagged = Identity.new!({:tagged, [x: nil, y: nil], style: :adjacent, tag: "a", content: "b"})

    assert {:error, %Quiddity.Error{message: message}} =
             Quiddity.digest(%{:a => "x", "a" => "y"}, tagged)

    assert message =~ "more than once"

    content = Identity.new!({:tagged, [x: :integer], style: :adjacent, tag: "t", content: "c"})

    assert {:error, %Quiddity.Error{message: message}} =
             Quiddity.digest(%{"t" => "x", :c => 1, "c" => 2}, content)

    assert message =~ "more than once"
  end

  test "a number beyond binary64 in an identity's JSON form is an error, not a crash" do
    huge = "1" <> String.duplicate("0", 400)
    text = ~s({"root": {"object": {"fields": {"a": {"kind": "integer", "quantize": #{huge}}}}}})

    assert {:error, %Quiddity.InvalidIdentity{message: message}} = Identity.from_json(text)
    assert message =~ "at most 2^64 - 1"
  end

  test "an optional any or null needs no union: both accept null already" do
    for kind <- [:any, :null] do
      book = Identity.new!({:object, a: Identity.field(kind, optional: true), b: :integer})

      assert Quiddity.digest!(%{"b" => 1}, book) ==
               Quiddity.digest!(%{"a" => nil, "b" => 1}, book)
    end
  end
end
