defmodule Quiddity.TypespecTest do
  use ExUnit.Case, async: true

  alias Quiddity.Identity
  alias Quiddity.Test.{Author, Shift, Typed}

  test "an exported identity takes its kinds from the struct's typespec" do
    {:ok, identity} = Quiddity.identity(Typed)
    doc = Identity.to_json(identity)
    fields = doc["definitions"]["Typed"]["object"]["fields"]

    assert fields["price"] == %{"kind" => "number", "decimals" => 2}
    assert fields["at"] == %{"kind" => %{"instant" => %{}}}
    assert fields["took"] == %{"kind" => %{"duration" => %{}}}
    assert fields["tags"] == %{"kind" => %{"set" => "string"}}
    assert fields["note"] == %{"kind" => %{"union" => ["null", "string"]}}
    assert fields["status"] == %{"kind" => "string"}
    assert fields["count"] == %{"kind" => "integer"}
    assert fields["author"] == %{"kind" => %{"ref" => "Author"}}
    assert fields["parent"] == %{"kind" => %{"union" => ["null", %{"ref" => "Typed"}]}}
    assert fields["meta"] == %{"kind" => %{"map" => %{"key" => "string", "value" => "any"}}}
    # A declared kind takes precedence over the typespec.
    assert fields["code"] == %{"kind" => "string"}
  end

  test "a naive date-time is an instant, and a time of day a duration" do
    {:ok, identity} = Quiddity.identity(Shift)
    fields = Identity.to_json(identity)["definitions"]["Shift"]["object"]["fields"]
    assert fields["starts"] == %{"kind" => %{"instant" => %{}}}
    assert fields["opens"] == %{"kind" => %{"duration" => %{}}}
  end

  test "a range of integers is an integer" do
    {:ok, identity} = Quiddity.identity(Quiddity.Test.Rated)
    fields = Identity.to_json(identity)["definitions"]["Rated"]["object"]["fields"]
    assert fields["stars"] == %{"kind" => "integer"}
  end

  test "the exported identity gives the struct's digest to its JSON form" do
    typed = %Typed{
      price: 12.989,
      at: ~U[2026-10-15 09:30:00Z],
      took: Duration.new!(minute: 1, second: 30),
      tags: ["b", "a"],
      note: nil,
      status: :open,
      count: 3,
      author: %Author{name: "Ada"},
      parent: %Typed{
        price: 1.5,
        at: ~U[2026-10-14 09:30:00Z],
        took: Duration.new!(day: 2),
        tags: [],
        note: "n",
        status: :closed,
        count: 0,
        author: %Author{name: "Bo"},
        parent: nil,
        meta: %{},
        code: "x"
      },
      meta: %{"k" => [1]},
      code: "y"
    }

    {:ok, identity} = Quiddity.identity(Typed)
    json = typed |> JSON.encode!() |> JSON.decode!()
    assert Quiddity.digest!(json, identity) == Quiddity.digest!(typed)
  end

  defmodule Untyped do
    # Defined in a test file: no compiled module, so no typespec to read.
    @derive Quiddity.Digester
    defstruct [:a]
    @type t :: %__MODULE__{a: integer()}
  end

  test "a field's identity applies to the structs it holds, and is exported so" do
    edition = %Quiddity.Test.Edition{isbn: "x", printing: 3}
    shelf = %Quiddity.Test.Shelf{one: edition, many: [edition], by: %{"a" => edition}, maybe: nil}
    short = %{"isbn" => "x"}

    assert Quiddity.digest!(shelf, :meaning) ==
             Quiddity.digest!(%{
               "one" => short,
               "many" => [short],
               "by" => %{"a" => short},
               "maybe" => nil
             })

    {:ok, identity} = Quiddity.identity(Quiddity.Test.Shelf, :meaning)
    json = Identity.to_json(identity)
    defs = json["definitions"]
    fields = defs[json["root"]["ref"]]["object"]["fields"]
    # The fields an exported edition has, through its ref.
    edition = fn %{"ref" => name} -> Map.keys(defs[name]["object"]["fields"]) end
    assert edition.(fields["one"]["kind"]) == ["isbn"]
    assert edition.(fields["many"]["kind"]["list"]) == ["isbn"]
    assert edition.(fields["by"]["kind"]["map"]["value"]) == ["isbn"]
    assert edition.(Enum.at(fields["maybe"]["kind"]["union"], 1)) == ["isbn", "printing"]

    source = %{
      "one" => %{"isbn" => "x", "printing" => 3},
      "many" => [%{"isbn" => "x", "printing" => 3}],
      "by" => %{"a" => %{"isbn" => "x", "printing" => 3}},
      "maybe" => nil
    }

    assert Quiddity.digest!(source, identity) == Quiddity.digest!(shelf, :meaning)

    # A MapSet, a container, takes the identity to its members too.
    assert Quiddity.Encoding.encode(
             MapSet.new([%Quiddity.Test.Edition{isbn: "x", printing: 3}]),
             :short
           ) ==
             Quiddity.Encoding.encode(MapSet.new([short]))
  end

  test "definitions are named by their structs and identities, as in Rust and Python" do
    {:ok, shelf} = Quiddity.identity(Quiddity.Test.Shelf, :meaning)
    json = Identity.to_json(shelf)
    assert json["root"] == %{"ref" => "Shelf/meaning"}
    assert Map.keys(json["definitions"]) == ["Edition", "Edition/short", "Shelf/meaning"]

    # Structs with the same name are told apart by their module paths.
    {:ok, two} = Quiddity.identity(Quiddity.Test.TwoEditions)

    assert Map.keys(Identity.to_json(two)["definitions"]) ==
             ["Edition", "Quiddity.Test.Other.Edition", "TwoEditions"]
  end

  test "without a readable typespec, fields export as any" do
    {:ok, identity} = Quiddity.identity(Untyped)

    assert Identity.to_json(identity)["definitions"]["Untyped"]["object"]["fields"]["a"] == %{
             "kind" => "any"
           }
  end
end
