defmodule Quiddity.EncoderTest do
  # Custom Quiddity.Digester implementations, through Quiddity.Encoder: each
  # function of the encoder, its misuse, and custom types under identities
  # (digested by their own rules under `any`, read as their fields under any
  # other kind). Every value vector is encoded by encoder calls in
  # vectors_test.exs.
  use ExUnit.Case, async: true

  alias Quiddity.{Encoder, Identity}

  defmodule Book do
    @derive {Quiddity.Digester,
             fields: [note: [omit_nil: true, kind: :string]],
             identities: [short: [only: [:title]]]}
    defstruct [:title, :pages, :note]
  end

  # A value encoded by a function given at run time, so that one struct
  # can test every way of encoding.
  defmodule Custom do
    defstruct [:encode]

    defimpl Quiddity.Digester do
      def encode(%{encode: encode}, identity, enc), do: encode.(enc, identity)
    end
  end

  defp custom(encode) when is_function(encode, 1),
    do: %Custom{encode: fn enc, _id -> encode.(enc) end}

  defp custom(encode) when is_function(encode, 2), do: %Custom{encode: encode}

  defp digest(encode), do: Quiddity.digest!(custom(encode))

  describe "scalars" do
    test "each encodes the value a plain term would be" do
      assert digest(&Encoder.null/1) == Quiddity.digest!(nil)
      assert digest(&Encoder.bool(&1, true)) == Quiddity.digest!(true)
      assert digest(&Encoder.int(&1, Integer.pow(2, 80))) == Quiddity.digest!(Integer.pow(2, 80))
      assert digest(&Encoder.float(&1, 1.5)) == Quiddity.digest!(1.5)
      assert digest(&Encoder.string(&1, <<255, 0>>)) == Quiddity.digest!(<<255, 0>>)
    end

    test "a float with an integer value is that integer" do
      assert digest(&Encoder.float(&1, 2.0)) == Quiddity.digest!(2)
      assert digest(&Encoder.float(&1, -0.0)) == Quiddity.digest!(0)
    end

    test "floats the BEAM cannot hold" do
      nan = digest(&Encoder.float(&1, :nan))
      inf = digest(&Encoder.float(&1, :infinity))
      neg = digest(&Encoder.float(&1, :neg_infinity))
      assert length(Enum.uniq([nan, inf, neg])) == 3
      assert nan == digest(&Encoder.float(&1, :nan))
    end
  end

  describe "plain terms" do
    test "value/2 encodes a term as Quiddity.digest/2 reads it" do
      term = %{"a" => [1, :b, MapSet.new([2])], c: ~U[2024-01-01 00:00:00Z]}
      assert digest(&Encoder.value(&1, term)) == Quiddity.digest!(term)
    end

    test "value/3 encodes a nested struct under one of its identities" do
      book = %Book{title: "Dune", pages: 412}
      assert digest(&Encoder.value(&1, book, :short)) == Quiddity.digest!(book, :short)
      refute digest(&Encoder.value(&1, book)) == Quiddity.digest!(book, :short)
    end
  end

  describe "containers" do
    test "a list keeps its order" do
      list = fn items ->
        digest(
          &Encoder.list(&1, fn l -> Enum.reduce(items, l, fn x, l -> Encoder.item(l, x) end) end)
        )
      end

      assert list.([1, "a"]) == Quiddity.digest!([1, "a"])
      refute list.([1, "a"]) == list.(["a", 1])
      assert list.([]) == Quiddity.digest!([])
    end

    test "item_with/2 encodes what a term cannot" do
      d =
        digest(
          &Encoder.list(&1, fn l ->
            Encoder.item_with(l, fn enc -> Encoder.float(enc, :nan) end)
          end)
        )

      refute d == Quiddity.digest!([nil])

      assert d ==
               digest(
                 &Encoder.list(&1, fn l ->
                   Encoder.item_with(l, fn enc -> Encoder.float(enc, :nan) end)
                 end)
               )
    end

    test "a set's order does not count, and repeated members are kept" do
      set = fn members ->
        digest(
          &Encoder.set(&1, fn s ->
            Enum.reduce(members, s, fn x, s -> Encoder.member(s, x) end)
          end)
        )
      end

      assert set.([1, 2]) == Quiddity.digest!(MapSet.new([2, 1]))
      assert set.([2, 1]) == set.([1, 2])
      refute set.([1, 1]) == set.([1])

      with_fun =
        digest(
          &Encoder.set(&1, fn s -> Encoder.member_with(s, fn enc -> Encoder.int(enc, 1) end) end)
        )

      assert with_fun == set.([1])
    end

    test "a map's order does not count, and entries with equal keys are kept" do
      map = fn entries ->
        digest(
          &Encoder.map(&1, fn m ->
            Enum.reduce(entries, m, fn {k, v}, m -> Encoder.entry(m, k, v) end)
          end)
        )
      end

      assert map.([{"a", 1}, {"b", 2}]) == Quiddity.digest!(%{"b" => 2, "a" => 1})
      assert map.([{"b", 2}, {"a", 1}]) == map.([{"a", 1}, {"b", 2}])
      assert map.([{:a, 1}, {"a", 2}]) == Quiddity.digest!(%{:a => 1, "a" => 2})
      refute map.([{"a", 1}, {"a", 2}]) == map.([{"a", 1}])
    end

    test "entry/4 encodes a value under an identity, and entry_with/3 encodes key and value" do
      book = %Book{title: "Dune", pages: 412}
      d = digest(&Encoder.map(&1, fn m -> Encoder.entry(m, "b", book, :short) end))

      assert d ==
               digest(fn enc ->
                 Encoder.map(enc, fn m ->
                   Encoder.entry_with(
                     m,
                     &Encoder.string(&1, "b"),
                     &Encoder.value(&1, book, :short)
                   )
                 end)
               end)
    end
  end

  describe "misuse" do
    test "an encoder holds one value" do
      assert_raise ArgumentError, ~r/one value/, fn ->
        digest(fn enc -> enc |> Encoder.int(1) |> Encoder.int(2) end)
      end
    end

    test "a builder's items, members and entries are added with its own functions" do
      assert_raise ArgumentError, ~r/item/, fn ->
        digest(&Encoder.list(&1, fn l -> Encoder.int(l, 1) end))
      end

      assert_raise ArgumentError, ~r/cannot be used/, fn -> digest(&Encoder.item(&1, 1)) end

      assert_raise ArgumentError, ~r/cannot be used/, fn ->
        digest(&Encoder.set(&1, fn s -> Encoder.item(s, 1) end))
      end

      assert_raise ArgumentError, ~r/cannot be used/, fn ->
        digest(&Encoder.map(&1, fn m -> Encoder.member(m, 1) end))
      end
    end

    test "a builder's function returns the builder" do
      assert_raise ArgumentError, ~r/must return its builder/, fn ->
        digest(&Encoder.list(&1, fn _l -> :ok end))
      end

      assert_raise ArgumentError, ~r/encoded no value/, fn ->
        digest(&Encoder.list(&1, fn l -> Encoder.item_with(l, fn enc -> enc end) end))
      end
    end

    test "an implementation encodes one value and returns its encoder" do
      assert {:error, %Quiddity.Error{message: message}} =
               Quiddity.digest(custom(fn enc -> enc end))

      assert message =~ "encoded no value"

      assert {:error, %Quiddity.Error{message: message}} =
               Quiddity.digest(custom(fn _enc -> :ok end))

      assert message =~ "must return the encoder it was given"
    end

    test "an implementation's errors are placed where its value is" do
      failing = custom(fn _enc -> raise %Quiddity.Error{path: "$.inner", message: "no"} end)

      assert {:error, %Quiddity.Error{path: "$.outer[1].inner"}} =
               Quiddity.digest(%{"outer" => [1, failing]})

      bad_term = custom(&Encoder.value(&1, %{"k" => {1}}))
      assert {:error, %Quiddity.Error{path: "$[0].k"}} = Quiddity.digest([bad_term])
    end
  end

  describe "identity names" do
    defmodule Edition do
      defstruct [:isbn, :printing]

      defimpl Quiddity.Digester do
        def identities, do: [:primary, :work]

        def encode(%{isbn: isbn}, :work, encoder), do: Encoder.string(encoder, isbn)

        def encode(%{isbn: isbn, printing: printing}, :primary, encoder),
          do: Encoder.value(encoder, [isbn, printing])
      end
    end

    defmodule Shelf do
      @derive {Quiddity.Digester, fields: [book: [identity: :short]]}
      defstruct [:book]
    end

    test "an implementation is called with the names it declares" do
      edition = %Edition{isbn: "9780141182803", printing: 3}
      assert Quiddity.digest!(edition, :work) == Quiddity.digest!("9780141182803")
      assert Quiddity.digest!(edition) == Quiddity.digest!(["9780141182803", 3])
    end

    test "asking for a name a type doesn't declare is an error" do
      edition = %Edition{isbn: "9780141182803", printing: 3}

      assert {:error, %Quiddity.Error{path: "$", message: message}} =
               Quiddity.digest(edition, :meaning)

      assert message =~ "Edition has no identity :meaning"
    end

    test "without identities/0, a type has the primary identity alone" do
      assert {:error, %Quiddity.Error{message: message}} =
               Quiddity.digest(custom(&Encoder.int(&1, 1)), :meaning)

      assert message =~ "Custom has no identity :meaning"

      assert {:error, %Quiddity.Error{path: "$[1]"}} =
               Quiddity.digest(
                 custom(
                   &Encoder.list(&1, fn l ->
                     l |> Encoder.item(1) |> Encoder.item(%Edition{isbn: "x"}, :nope)
                   end)
                 )
               )
    end

    test "the standard library's types are digested alike under every identity" do
      for value <- [
            ~U[2024-01-01 00:00:00Z],
            ~N[2024-01-01 00:00:00],
            ~D[2024-01-01],
            ~T[09:30:00],
            Duration.new!(minute: 1),
            MapSet.new([1, 2]),
            Quiddity.digest!(1)
          ] do
        assert Quiddity.digest!(value, :meaning) == Quiddity.digest!(value), inspect(value)
      end
    end

    test "a field's identity reaches the standard library's values it holds" do
      at = ~U[2024-01-01 00:00:00Z]
      day = ~D[2024-01-01]

      assert Quiddity.digest!(%Shelf{book: [at, MapSet.new([day])]}) ==
               Quiddity.digest!(%{"book" => [at, MapSet.new([day])]})
    end

    test "a name given with a value that is not a struct is ignored" do
      assert Quiddity.digest!(%Shelf{book: nil}) == Quiddity.digest!(%{"book" => nil})
      assert digest(&Encoder.value(&1, %{"a" => 1}, :short)) == Quiddity.digest!(%{"a" => 1})
    end

    test "an identity has no exported identity of its own" do
      assert {:error, %Quiddity.Error{}} = Quiddity.identity(Quiddity.Identity)
    end
  end

  describe "with the derive" do
    defmodule Pair do
      @derive Quiddity.Digester
      defstruct [:left, :right]
    end

    defmodule CustomPair do
      defstruct [:left, :right]

      defimpl Quiddity.Digester do
        def encode(%{left: left, right: right}, :primary, enc) do
          Encoder.map(enc, fn m ->
            m |> Encoder.entry("left", left) |> Encoder.entry("right", right)
          end)
        end
      end
    end

    test "a custom implementation and a derived one can give the same digest" do
      for {l, r} <- [{1, "a"}, {nil, [1, 2]}, {%{a: 1}, MapSet.new([:x])}] do
        assert Quiddity.digest!(%CustomPair{left: l, right: r}) ==
                 Quiddity.digest!(%Pair{left: l, right: r})
      end
    end

    defmodule Holder do
      @derive {Quiddity.Digester,
               fields: [
                 extra: [flatten: true],
                 tags: [encode_as: :set],
                 count: [quantize: 10],
                 empty: [omit_empty: true],
                 none: [omit_nil: true]
               ]}
      defstruct [:name, :extra, :tags, :count, :empty, :none]
    end

    test "a field setting on a value with its own Digester is an error" do
      assert {:error, %Quiddity.Error{path: "$.extra", message: message}} =
               Quiddity.digest(%Holder{name: "n", extra: %CustomPair{left: 1, right: 2}})

      assert message =~ "has its own Quiddity.Digester"

      list = custom(&Encoder.list(&1, fn l -> l |> Encoder.item("b") |> Encoder.item("a") end))

      assert {:error, %Quiddity.Error{path: "$.tags", message: message}} =
               Quiddity.digest(%Holder{name: "n", tags: list})

      assert message =~
               "encode_as: :set needs a list, not a Quiddity.EncoderTest.Custom, " <>
                 "which has its own Quiddity.Digester"

      assert {:error, %Quiddity.Error{path: "$.count", message: message}} =
               Quiddity.digest(%Holder{name: "n", tags: [], count: custom(&Encoder.int(&1, 17))})

      assert message =~
               "quantize applies to integers and times, not a Quiddity.EncoderTest.Custom, " <>
                 "which has its own Quiddity.Digester"
    end

    test "field settings apply to plain values and derived structs" do
      holder = %Holder{
        name: "n",
        extra: %Pair{left: 1, right: 2},
        tags: ["b", "a"],
        count: 17,
        empty: [],
        none: nil
      }

      assert Quiddity.digest!(holder) ==
               Quiddity.digest!(%{
                 "name" => "n",
                 "left" => 1,
                 "right" => 2,
                 "tags" => MapSet.new(["a", "b"]),
                 "count" => 10
               })
    end
  end

  describe "custom types under an identity" do
    # A picture is digested by its rough shape, not its exact bytes.
    defmodule Picture do
      defstruct [:pixels]

      defimpl Quiddity.Digester do
        def encode(%{pixels: pixels}, _identity, enc),
          do: Encoder.int(enc, div(byte_size(pixels), 10))
      end
    end

    defp id(json), do: Identity.from_json!(json)

    test "under any, at any depth, a value keeps its own encoding" do
      a = %{"x" => %Picture{pixels: "0123456789ab"}, "y" => [%Picture{pixels: "short"}]}
      b = %{"x" => %Picture{pixels: "0123456789cd"}, "y" => [%Picture{pixels: "other"}]}
      any = id(%{"root" => "any"})
      assert Quiddity.digest!(a, any) == Quiddity.digest!(b, any)
      assert Quiddity.digest!(a, any) == Quiddity.digest!(a)

      map = id(%{"root" => %{"map" => %{"key" => "string", "value" => "any"}}})
      assert Quiddity.digest!(a, map) == Quiddity.digest!(b, map)
    end

    test "a map read as a list keeps its values' own encodings" do
      ordered =
        id(%{
          "root" => %{
            "object" => %{
              "fields" => %{"x" => %{"kind" => "any"}, "y" => %{"kind" => "any"}},
              "order" => ["x", "y"]
            }
          }
        })

      a = %{"x" => %Picture{pixels: "0123456789ab"}, "y" => %Picture{pixels: "short"}}
      b = %{"x" => %Picture{pixels: "0123456789cd"}, "y" => %Picture{pixels: "other"}}
      assert Quiddity.digest!(a, ordered) == Quiddity.digest!(b, ordered)
      assert Quiddity.digest!(a, ordered) == Quiddity.digest!([1, 0])
    end

    test "under its own exported identity, a derived struct's fields give its own digest" do
      {:ok, book_identity} = Quiddity.identity(Book)
      {:ok, short} = Quiddity.identity(Book, :short)
      book = %Book{title: "Dune", pages: 412.0, note: "kept out of :short"}

      hybrid =
        Identity.new!({:object, main: book_identity, also: short, label: :string})

      custom_parts = %{
        "main" => custom(&Encoder.value(&1, book)),
        "also" => custom(&Encoder.value(&1, book, :short)),
        "label" => "x"
      }

      assert Quiddity.digest!(%{main: book, also: book, label: :x}, hybrid) ==
               Quiddity.digest!(custom_parts)

      assert Quiddity.digest!(book, book_identity) == Quiddity.digest!(book)
    end

    test "a union reads a struct as an object" do
      {:ok, book_identity} = Quiddity.identity(Book)
      book = %Book{title: "Dune", pages: 412}
      union = Identity.new!({:union, [:string, book_identity]})
      assert Quiddity.digest!(book, union) == Quiddity.digest!(book)
    end

    test "under any other kind the identity takes precedence, and a struct is read as its fields" do
      picture = %Picture{pixels: "0123456789"}
      fields = Identity.new!({:object, p: {:object, pixels: :string}})

      assert Quiddity.digest!(%{"p" => picture}, fields) ==
               Quiddity.digest!(%{"p" => %{"pixels" => "0123456789"}}, fields)

      assert {:error, %Quiddity.Error{path: "$.p", message: "integer does not accept an object"}} =
               Quiddity.digest(%{"p" => picture}, Identity.new!({:object, p: :integer}))

      assert {:error, %Quiddity.Error{path: "$.p", message: "list does not accept an object"}} =
               Quiddity.digest(%{"p" => picture}, Identity.new!({:object, p: {:list, :any}}))

      title = Identity.new!({:object, title: :string})

      assert Quiddity.digest!(%Book{title: "Dune", pages: 1}, title) ==
               Quiddity.digest!(%{"title" => "Dune"}, title)

      {:ok, short} = Quiddity.identity(Book, :short)

      assert {:error, %Quiddity.Error{message: "list does not accept an object"}} =
               Quiddity.digest(%Book{title: "Dune", pages: 1}, Identity.new!({:list, short}))
    end

    test "the standard library's types are source values, whatever kind reads them" do
      instant = Identity.new!({:object, at: :instant, on: :string, set: {:set, :integer}})
      value = %{at: ~U[2024-01-01 00:00:00Z], on: ~D[2026-10-15], set: MapSet.new([1, 2])}

      assert Quiddity.digest!(value, instant) ==
               Quiddity.digest!(%{
                 "at" => 1_704_067_200_000_000_000,
                 "on" => "2026-10-15",
                 "set" => MapSet.new([1, 2])
               })
    end

    test "a struct that does not implement the protocol is an error under `:any`" do
      assert {:error, %Quiddity.Error{message: message}} =
               Quiddity.digest(%{"u" => %URI{}}, Identity.new!({:object, u: :any}))

      assert message =~ "URI does not implement Quiddity.Digester"
    end

    test "under an explicit kind, a struct without an implementation is read as its fields" do
      host = Identity.new!({:object, host: :string})
      assert Quiddity.digest!(%URI{host: "x"}, host) == Quiddity.digest!(%{"host" => "x"}, host)
    end
  end
end
