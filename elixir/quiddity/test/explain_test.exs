defmodule Quiddity.ExplainTest do
  # Quiddity.explain/2: a digest, and the value it hashed, read back from its
  # encoding. The text is the same as the Python and TypeScript packages'
  # for the same encoding.
  use ExUnit.Case, async: true

  alias Quiddity.{Explain, Identity}

  @path Path.expand("../../../test-vectors/quiddity-v1.json", __DIR__)

  # A value as Explain.parse/3 gives it, encoded again (spec 3).
  defp reencode({:null}), do: <<0x01>>
  defp reencode({:bool, b}), do: if(b, do: <<0x03>>, else: <<0x02>>)
  defp reencode({:int, n}), do: IO.iodata_to_binary(Quiddity.Value.int(n))
  defp reencode({:float, :nan}), do: <<0x7FF8000000000000::64, 0x11>>
  defp reencode({:float, :infinity}), do: <<0x7FF0000000000000::64, 0x11>>
  defp reencode({:float, :neg_infinity}), do: <<0xFFF0000000000000::64, 0x11>>
  defp reencode({:float, x}), do: <<x::float-big-64, 0x11>>
  defp reencode({:string, b}), do: <<b::binary, byte_size(b)::64, 0x20>>
  defp reencode({:digest, d}), do: <<d::binary, 0x22>>

  defp reencode({:map, entries}) do
    body = for {k, v} <- entries, into: <<>>, do: reencode(k) <> reencode(v)
    <<body::binary, length(entries)::64, 0x32>>
  end

  defp reencode({kind, items}) do
    body = for x <- items, into: <<>>, do: reencode(x)
    <<body::binary, length(items)::64, if(kind == :list, do: 0x30, else: 0x31)>>
  end

  if File.exists?(@path) do
    test "every vector encoding reads back" do
      {:ok, vectors} = Quiddity.JSON.decode(File.read!(@path))

      encodings =
        Enum.map(vectors["values"], & &1["encoding"]) ++
          for(c <- vectors["identities"], k <- c["cases"], k["encoding"], do: k["encoding"])

      for h <- encodings do
        e = Base.decode16!(h, case: :lower)
        assert {v, 0} = Explain.parse(e), h
        assert reencode(v) == e, h
        Explain.show(e)
      end
    end
  else
    @tag skip: "test-vectors/quiddity-v1.json is not present"
    test "every vector encoding reads back", do: :ok
  end

  defmodule Book do
    @derive {Quiddity.Digester,
             except: [:last_opened],
             domain: "example.book",
             fields: [
               title: [rename: "name"],
               catalogued: [quantize: 1_000_000_000],
               subtitle: [omit_nil: true]
             ],
             identities: [short: [only: [:title]]]}
    defstruct [:title, :catalogued, :subtitle, :last_opened]
  end

  defp book,
    do: %Book{title: "Dune", catalogued: ~U[2026-01-01 00:00:00.750000Z], last_opened: nil}

  test "the digest is the one digest! gives" do
    for v <- [nil, %{"a" => [1.0, "x"]}, MapSet.new(["k", "j"]), [<<0xFF>>], 2 ** 70] do
      assert hd(String.split(Quiddity.explain!(v), "\n")) == "digest: #{Quiddity.digest!(v)}"
    end

    assert hd(String.split(Quiddity.explain!(book(), :short), "\n")) ==
             "digest: #{Quiddity.digest!(book(), :short)}"
  end

  test "equal values have equal explanations" do
    assert Quiddity.explain!(%{"a" => [1.0], "b" => MapSet.new([2, 1])}) ==
             Quiddity.explain!(%{b: MapSet.new([1, 2]), a: [1]})
  end

  test "a derived struct shows what counted, and its domain" do
    assert Quiddity.explain!(book()) ==
             Enum.join(
               [
                 "digest: #{Quiddity.digest!(book())}",
                 "domain: example.book",
                 "map, 2 entries",
                 ~s(  "catalogued": integer 1767225600000000000),
                 ~s(  "name": string "Dune")
               ],
               "\n"
             )
  end

  test "under a dynamic identity" do
    {:ok, identity} =
      Identity.from_json(
        ~s({"domain": "example.id", "root": {"object": {"fields": {"id": {"kind": "integer"}}, "order": ["id"]}}})
      )

    source = %{"id" => "42", "ignored" => 1}

    assert Quiddity.explain(source, identity) ==
             {:ok,
              Enum.join(
                [
                  "digest: #{Quiddity.digest!(source, identity)}",
                  "domain: example.id",
                  "list, 1 item",
                  "  integer 42"
                ],
                "\n"
              )}
  end

  # A float no Elixir term holds, written by Quiddity.Encoder.float/2.
  defmodule Special do
    defstruct [:float]

    defimpl Quiddity.Digester do
      def encode(%{float: x}, _identity, enc), do: Quiddity.Encoder.float(enc, x)
    end
  end

  test "every kind of value is shown" do
    map = %{1 => "a", <<0xFF>> => "b", [1, 2] => "c"}

    value = [
      %Special{float: :nan},
      %Special{float: :neg_infinity},
      1.5,
      1.0e-7,
      <<0xFF, 0x00>>,
      # A lone surrogate, as WTF-8 (spec 2.3).
      <<0xED, 0xA0, 0x80>>,
      "é\n",
      [],
      %{},
      MapSet.new(),
      nil,
      true,
      map
    ]

    assert value |> Quiddity.explain!() |> String.split("\n") |> tl() == [
             "list, 13 items",
             "  float nan",
             "  float -inf",
             "  float 1.5",
             "  float 1e-07",
             "  string, 2 bytes ff00",
             ~s(  string "\\ud800"),
             ~s(  string "é\\n"),
             "  list, empty",
             "  map, empty",
             "  set, empty",
             "  null",
             "  true",
             "  map, 3 entries (digest sha256:a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5)",
             ~s(    integer 1: string "a"),
             "    key: list, 2 items",
             "        integer 1",
             "        integer 2",
             ~s(    value: string "c"),
             ~s(    string, 1 byte ff: string "b")
           ]

    # The map is longer than 32 bytes, so the list holds its digest (spec
    # 3.6), shown after it: the map's own digest.
    assert map |> Quiddity.explain!() |> String.split("\n") == [
             "digest: sha256:a77aa576bd3f4a5a353d663f93609f9084ca9e89135b746d2c8833e43b9047e5",
             "map, 3 entries",
             ~s(  integer 1: string "a"),
             "  key: list, 2 items",
             "      integer 1",
             "      integer 2",
             ~s(  value: string "c"),
             ~s(  string, 1 byte ff: string "b")
           ]
  end

  test "a long list's contents are shown, as are a set's and a map's" do
    long = Enum.map(1..5, &"item #{&1}")
    {:ok, identity} = Identity.from_json(~s({"root": {"list": {"list": "string"}}}))

    for text <- [Quiddity.explain!([long]), Quiddity.explain!([long], identity)] do
      assert ["list, 1 item", "  list, 5 items (digest sha256:" <> _ | items] =
               text |> String.split("\n") |> tl()

      assert items == Enum.map(long, &~s(    string "#{&1}"))
    end
  end

  test "a value with no digest is an error, and leaves digesting as it was" do
    assert {:error, %Quiddity.Error{path: "$[0]"}} = Quiddity.explain([{:ok, 1}])
    assert_raise Quiddity.Error, fn -> Quiddity.explain!(%{}, :short) end
    assert Process.get(:quiddity_recording) == nil
  end
end
