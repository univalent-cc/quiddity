defmodule Quiddity.DeriveTest do
  use ExUnit.Case, async: true

  alias Quiddity.{Digest, Identity}

  defmodule Author do
    @derive [Quiddity.Digester, JSON.Encoder]
    defstruct [:name, :born]
  end

  defmodule Book do
    @derive {Quiddity.Digester,
             except: [:last_opened],
             domain: "example.book",
             fields: [
               subtitle: [omit_nil: true],
               genres: [encode_as: :set, omit_empty: true],
               catalogued_at: [quantize: 1_000_000_000],
               price: [decimals: 2],
               title: [rename: "name"]
             ],
             identities: [
               meaning: [fields: [pages: [skip: true]]]
             ]}
    defstruct [:title, :pages, :subtitle, :genres, :catalogued_at, :price, :authors, :last_opened]
  end

  defp book(overrides \\ []) do
    struct!(
      %Book{
        title: "Moby Dick",
        pages: 635,
        subtitle: nil,
        genres: ["novel", "adventure"],
        catalogued_at: ~U[2026-10-14 09:30:00.250Z],
        price: 12.5,
        authors: [%Author{name: "Herman Melville", born: 1819}],
        last_opened: DateTime.utc_now()
      },
      overrides
    )
  end

  test "fields that do not count leave the digest unchanged" do
    base = Quiddity.digest!(book())
    assert Quiddity.digest!(book(last_opened: ~U[2000-01-01 00:00:00Z])) == base
    assert Quiddity.digest!(book(genres: ["adventure", "novel"])) == base
    assert Quiddity.digest!(book(catalogued_at: ~U[2026-10-14 09:30:00.900Z])) == base
    assert Quiddity.digest!(book(price: 12.501)) == base
    refute Quiddity.digest!(book(pages: 720)) == base
  end

  test "the digest is the map it describes, in the struct's domain" do
    b = book(genres: [], price: 12.5)

    expected =
      Quiddity.digest!(%{
        "name" => b.title,
        "pages" => 635,
        "catalogued_at" => 1_791_970_200_000_000_000,
        "price" => 12.5,
        "authors" => [%{"name" => "Herman Melville", "born" => 1819}]
      })
      |> Digest.in_domain("example.book")

    # A nested digest is digested as its text form.
    assert Quiddity.digest!(%{d: Quiddity.digest!("x")}) ==
             Quiddity.digest!(%{d: to_string(Quiddity.digest!("x"))})

    assert Quiddity.digest!(b) == expected
  end

  test "additional identities" do
    a = book(pages: 635)
    b = book(pages: 720)
    refute Quiddity.digest!(a) == Quiddity.digest!(b)
    assert Quiddity.digest!(a, :meaning) == Quiddity.digest!(b, :meaning)
    assert {:error, %Quiddity.Error{message: message}} = Quiddity.digest(a, :routing)
    assert message =~ "has no identity :routing"
  end

  test "set fields keep repeated members" do
    refute Quiddity.digest!(book(genres: ["novel", "novel"])) ==
             Quiddity.digest!(book(genres: ["novel"]))
  end

  defmodule Page do
    @derive Quiddity.Digester
    defstruct [:number, :size]
  end

  defmodule Query do
    @derive {Quiddity.Digester, fields: [page: [flatten: true]]}
    defstruct [:term, :page]
  end

  test "flatten digests a struct's members as members of the containing map" do
    q = %Query{term: "t", page: %Page{number: 2, size: 20}}
    assert Quiddity.digest!(q) == Quiddity.digest!(%{term: "t", number: 2, size: 20})
    assert Quiddity.digest!(%Query{term: "t", page: nil}) == Quiddity.digest!(%{term: "t"})
  end

  defmodule Clash do
    @derive {Quiddity.Digester, fields: [page: [flatten: true]]}
    defstruct [:number, :page]
  end

  test "a key that appears twice because of a flattened field is an error" do
    assert {:error, %Quiddity.Error{message: message}} =
             Quiddity.digest(%Clash{number: 1, page: %Page{number: 2, size: 3}})

    assert message =~ ~s(the key "number" appears twice)
  end

  test "a key that appears twice because of a flattened map is an error" do
    for page <- [%{"number" => 2}, %{number: 2}] do
      assert {:error, %Quiddity.Error{message: message}} =
               Quiddity.digest(%Clash{number: 1, page: page})

      assert message =~ ~s(the key "number" appears twice)
    end
  end

  defmodule Position do
    @derive {Quiddity.Digester,
             encode_as: :list,
             fields: [seen: [skip: true], at: [kind: :instant, quantize: 1_000_000_000]]}
    defstruct [:line, :column, :seen, :at]
  end

  defmodule Nothing do
    @derive {Quiddity.Digester, encode_as: :list}
    defstruct []
  end

  test "encode_as: :list digests the fields' values in the order they are declared" do
    position = %Position{line: 3, column: 7, seen: true, at: ~U[2026-01-01 00:00:00.750000Z]}

    assert Quiddity.digest!(position) ==
             Quiddity.digest!([3, 7, ~U[2026-01-01 00:00:00Z]])

    assert Quiddity.digest!(%Nothing{}) == Quiddity.digest!([])

    assert Quiddity.Identity.to_json(Quiddity.identity!(Position))["definitions"]["Position"] ==
             %{
               "object" => %{
                 "fields" => %{
                   "line" => %{"kind" => "any"},
                   "column" => %{"kind" => "any"},
                   "at" => %{"kind" => %{"instant" => %{}}, "quantize" => 1_000_000_000}
                 },
                 "order" => ["line", "column", "at"]
               }
             }
  end

  test "encode_as: :list leaves no field out" do
    for {opts, message} <- [
          {[encode_as: :list, fields: [a: [omit_nil: true]]], "`omit_nil` applies only"},
          {[encode_as: :list, fields: [a: [omit_empty: true]]], "`omit_empty` applies only"},
          {[encode_as: :list, fields: [a: [flatten: true]]], "`flatten` applies only"},
          {[encode_as: :tuple], "must be `:map` or `:list`"}
        ] do
      code = """
      defmodule BadList#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      error = assert_raise ArgumentError, fn -> Code.eval_string(code) end
      assert Exception.message(error) =~ message
    end
  end

  defmodule Camel do
    @derive {Quiddity.Digester, rename_all: :camel_case}
    defstruct [:first_name, :last_name]
  end

  test "rename_all" do
    assert Quiddity.digest!(%Camel{first_name: "A", last_name: "B"}) ==
             Quiddity.digest!(%{"firstName" => "A", "lastName" => "B"})
  end

  test "options are checked when the struct is compiled" do
    for {opts, message} <- [
          {[fields: [missing: [skip: true]]], ":missing is not a field"},
          {[fields: [a: [colour: :red]]], "unknown option for field :a :colour"},
          {[only: [:a], except: [:b]], "cannot be combined"},
          {[fields: [a: [quantize: 0]]], "positive integer"},
          {[fields: [a: [rename: "b"]]], ~s(two fields have the key "b")},
          {[rename_all: :shouting], "rename_all"},
          {[identities: [primary: []]], "primary identity"}
        ] do
      code = """
      defmodule Bad#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      error = assert_raise ArgumentError, fn -> Code.eval_string(code) end
      assert Exception.message(error) =~ message
    end
  end

  test "each option's value is checked when the struct is compiled" do
    for {opts, message} <- [
          {[domain: ""], "`domain` must be a non-empty string"},
          {[domain: :books], "`domain` must be a non-empty string"},
          {[fields: :a], "`fields` must be a keyword list"},
          {[fields: [a: [rename: ""]]], "`rename` must be a non-empty string"},
          {[fields: [a: [rename: :b]]], "`rename` must be a non-empty string"},
          {[fields: [a: [quantize: 10, decimals: 2]]], "has quantize or decimals, not both"},
          {[fields: [a: [quantize: 1.5]]], "`quantize` must be a positive integer"},
          {[fields: [a: [decimals: 301]]], "`decimals` must be an integer from -300 to 300"},
          {[fields: [a: [decimals: 1.5]]], "`decimals` must be an integer from -300 to 300"},
          {[fields: [a: [encode_as: :list]]], "a field's `encode_as` must be `:set`"},
          {[fields: [a: [encode_as: :set, quantize: 10]]], "a set cannot be rounded"},
          {[fields: [a: [flatten: true, rename: "b"]]], "`flatten` cannot be combined"},
          {[fields: [a: [flatten: true, omit_nil: true]]], "`flatten` cannot be combined"}
        ] do
      code = """
      defmodule BadValue#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      error = assert_raise ArgumentError, fn -> Code.eval_string(code) end
      assert Exception.message(error) =~ message, inspect(opts)
    end
  end

  test "errors say where" do
    assert {:error, %Quiddity.Error{path: "$.name"}} = Quiddity.digest(book(title: {1}))

    bad = book(authors: [%Author{name: "a"}, %Author{name: {1}}])
    assert {:error, %Quiddity.Error{path: "$.authors[1].name"}} = Quiddity.digest(bad)
  end

  defmodule Meter do
    @derive [Quiddity.Digester, JSON.Encoder]
    defstruct [:label, :serial]
  end

  defmodule Reading do
    @derive {Quiddity.Digester,
             domain: "example.reading",
             fields: [
               price: [kind: :number, decimals: 2],
               at: [kind: :instant, quantize: 1_000_000_000],
               tags: [kind: {:list, :string}, encode_as: :set],
               note: [kind: :string, omit_nil: true],
               meter: [kind: Meter]
             ]}
    @derive JSON.Encoder
    defstruct [:price, :at, :tags, :note, :meter]
  end

  test "a struct exports its identity, which gives its digest to its JSON form" do
    {:ok, identity} = Quiddity.identity(Reading)
    doc = Identity.to_json(identity)
    assert doc["root"] == %{"ref" => "Reading"}
    assert doc["domain"] == "example.reading"
    assert Map.keys(doc["definitions"]) == ["Meter", "Reading"]

    reading = %Reading{
      price: 12.989,
      at: ~U[2026-10-14 09:30:00.250Z],
      tags: ["b", "a"],
      note: nil,
      meter: %Meter{label: "x", serial: "y"}
    }

    json = reading |> JSON.encode!() |> JSON.decode!()
    assert Quiddity.digest!(json, identity) == Quiddity.digest!(reading)
  end

  test "options that cannot work together are refused when the struct is compiled" do
    for {opts, message} <- [
          {[fields: [a: [encode_as: :set, quantize: 10]]], "a set cannot be rounded"},
          {[fields: [a: [encode_as: :set, decimals: 2]]], "a set cannot be rounded"},
          {[only: [:c]], ":c in `only` or `except` is not a field"},
          {[except: [:c]], ":c in `only` or `except` is not a field"},
          {[identities: [short: [only: [:c]]]], ":c in `only` or `except` is not a field"},
          {[fields: [a: [kind: :string, quantize: 10]]], "field :a: "},
          {[fields: [a: [kind: :string, decimals: 2]]], "field :a: "},
          {[fields: [a: [kind: :string, encode_as: :set]]], "needs a list kind, not :string"}
        ] do
      code = """
      defmodule Bad#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      error = assert_raise ArgumentError, fn -> Code.eval_string(code) end
      assert Exception.message(error) =~ message
    end
  end

  test "declared kinds that agree with a field's options compile" do
    for opts <- [
          [fields: [a: [kind: :integer, quantize: 10]]],
          [fields: [a: [kind: :number, decimals: 2]]],
          [fields: [a: [kind: {:list, :string}, encode_as: :set]]],
          [fields: [a: [kind: :any, omit_nil: true]]]
        ] do
      code = """
      defmodule Good#{System.unique_integer([:positive])} do
        @derive {Quiddity.Digester, #{inspect(opts)}}
        defstruct [:a, :b]
      end
      """

      assert {{:module, _, _, _}, _} = Code.eval_string(code)
    end
  end

  defmodule Note do
    @derive {Quiddity.Digester, fields: [text: [omit_nil: true]]}
    defstruct [:text]
  end

  defmodule Count do
    @derive {Quiddity.Digester, fields: [n: [quantize: 10]]}
    defstruct [:n]
  end

  test "a field left out when nil, with no declared kind, exports as any" do
    {:ok, identity} = Quiddity.identity(Note)

    assert Identity.to_json(identity)["definitions"]["Note"] ==
             %{"object" => %{"fields" => %{"text" => %{"kind" => "any", "omit" => ["none"]}}}}

    assert Quiddity.digest!(%Note{text: "x"}) == Quiddity.digest!(%{"text" => "x"}, identity)
  end

  test "a rounded field with no declared kind cannot be exported" do
    assert {:error, %Quiddity.Error{path: "$.n", message: message}} = Quiddity.identity(Count)
    assert message =~ "declare it with `kind:`"
  end

  test "a value that cannot be rounded is an error that digest/2 returns" do
    assert {:error, %Quiddity.Error{path: "$.n", message: message}} =
             Quiddity.digest(%Count{n: "x"})

    assert message =~ "quantize applies to integers and times, not a string"
  end
end
