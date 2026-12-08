defmodule Quiddity.StaticVectors do
  @moduledoc false
  # Checks for the generated test/static_vectors_test.exs: the identity
  # vectors translated into structs deriving Quiddity.Digester
  # (test-vectors/elixir_static.py).

  import ExUnit.Assertions

  # A float from its binary64 bits.
  def f(bits) do
    <<x::float-64>> = <<bits::64>>
    x
  end

  # The struct's exported identity, under its identity `name`, means what
  # the vector's identity means.
  def check_export(module, vector, name \\ :primary) do
    exported = module |> Quiddity.identity!(name) |> Quiddity.Identity.to_json()
    expected = vector |> Quiddity.Identity.from_json!() |> Quiddity.Identity.to_json()

    assert exported["domain"] == expected["domain"]

    assert same?(
             exported["root"],
             expected["root"],
             Map.get(exported, "definitions", %{}),
             Map.get(expected, "definitions", %{}),
             MapSet.new()
           ),
           "exported:\n#{inspect(exported, pretty: true)}\nvector:\n#{inspect(expected, pretty: true)}"
  end

  # Each value's digest through the static API is the vector's.
  def check_digest(cases) do
    failures =
      for {source, value, digest, how} <- cases,
          (got = to_string(how.(value))) != digest,
          do: "#{source}\n    static   #{got}\n    expected #{digest}"

    assert failures == [],
           "#{length(failures)} of #{length(cases)} differ:\n" <> Enum.join(failures, "\n")
  end

  # Whether kinds `a` and `b`, whose refs name `da` and `db`, mean the same:
  # refs are followed on both sides, a pair of definitions already being
  # compared is taken to be the same (so that a recursive type compares
  # equal however it is named or unrolled), a union's alternatives are
  # matched in any order, and fields and variants are named by their keys
  # and labels. Elixir's export, as Rust's (spec 6.8), names a field by its
  # key and writes no rename, and writes a field omitted when empty as
  # `{"union": ["null", k]}` omitted when null and when empty.
  defp same?(%{"ref" => n} = a, %{"ref" => m} = b, da, db, seen)
       when map_size(a) == 1 and map_size(b) == 1 do
    MapSet.member?(seen, {n, m}) or same?(da[n], db[m], da, db, MapSet.put(seen, {n, m}))
  end

  defp same?(%{"ref" => n} = a, b, da, db, seen) when map_size(a) == 1,
    do: same?(da[n], b, da, db, seen)

  defp same?(a, %{"ref" => m} = b, da, db, seen) when map_size(b) == 1,
    do: same?(a, db[m], da, db, seen)

  defp same?(%{} = a, %{} = b, da, db, seen) do
    {a, b} = {normal(a), normal(b)}

    Map.keys(a) == Map.keys(b) and
      Enum.all?(a, fn
        {"union", alts} -> matched?(alts, b["union"], da, db, seen)
        {k, v} -> same?(v, b[k], da, db, seen)
      end)
  end

  defp same?(a, b, da, db, seen) when is_list(a) and is_list(b),
    do:
      length(a) == length(b) and
        Enum.all?(Enum.zip(a, b), fn {x, y} -> same?(x, y, da, db, seen) end)

  defp same?(a, b, _da, _db, _seen), do: a == b

  # Every alternative of `as` has one in `bs` that means the same, and the
  # other way round.
  defp matched?(as, bs, da, db, seen) do
    length(as) == length(bs) and
      Enum.all?(as, fn a -> Enum.any?(bs, &same?(a, &1, da, db, seen)) end) and
      Enum.all?(bs, fn b -> Enum.any?(as, &same?(&1, b, da, db, seen)) end)
  end

  # An object's fields named by their keys, and omitted when empty as
  # exported; a tagged union's variants named by their labels.
  defp normal(%{"fields" => fields} = o) do
    keyed = Map.new(fields, fn {name, f} -> {Map.get(f, "rename", name), as_exported(f)} end)

    o =
      case o do
        %{"order" => order} ->
          Map.put(o, "order", Enum.map(order, &Map.get(fields[&1], "rename", &1)))

        _ ->
          o
      end

    Map.put(o, "fields", keyed)
  end

  defp normal(%{"variants" => variants} = t),
    do:
      Map.put(
        t,
        "variants",
        Map.new(variants, fn {n, v} -> {Map.get(v, "rename", n), Map.delete(v, "rename")} end)
      )

  defp normal(k), do: k

  defp as_exported(field) do
    field = Map.delete(field, "rename")
    omit = Map.get(field, "omit", [])

    if "empty" in omit and "none" not in omit do
      kind = field["kind"]

      kind =
        if kind in ["any", "null"] or (is_map(kind) and "null" in Map.get(kind, "union", [])),
          do: kind,
          else: %{"union" => ["null", kind]}

      field |> Map.put("kind", kind) |> Map.put("omit", ["empty", "none"])
    else
      Map.update(field, "omit", [], &Enum.sort/1) |> drop_empty_omit()
    end
  end

  defp drop_empty_omit(%{"omit" => []} = f), do: Map.delete(f, "omit")
  defp drop_empty_omit(f), do: f
end
