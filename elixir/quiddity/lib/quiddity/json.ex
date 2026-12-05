defmodule Quiddity.JSON do
  @moduledoc false
  # JSON text read as spec 2.7 maps it: an integer without fraction or
  # exponent within -2^63..2^64-1 is that integer, and any other number the
  # nearest binary64 value. Elixir's JSON module decodes large integers
  # exactly and keeps the first of repeated names, so OTP's :json decoder is
  # used with these rules.
  #
  # `decode/1` gives Elixir terms, in which an object with a repeated member
  # name is an error, as an identity's JSON form is read. `decode_value/1`
  # gives data-model values, in which such an object keeps every member, as
  # a map with equal keys (spec 2.1).

  @min -Integer.pow(2, 63)
  @max Integer.pow(2, 64) - 1

  @doc "Decodes JSON text; `{:ok, term}` or `{:error, message}`."
  def decode(text) when is_binary(text) do
    run(text, %{null: nil, integer: &integer/1, object_finish: &object_finish/2})
  end

  @doc "Decodes JSON text as a data-model value; `{:ok, value}` or `{:error, message}`."
  def decode_value(text) when is_binary(text) do
    decoders = %{
      null: nil,
      integer: &integer/1,
      object_finish: fn pairs, old_acc -> {{:object, pairs}, old_acc} end
    }

    with {:ok, term} <- run(text, decoders), do: {:ok, model(term)}
  end

  defp model({:object, pairs}), do: {:map, Enum.map(pairs, fn {k, v} -> {k, model(v)} end)}
  defp model(list) when is_list(list), do: {:list, Enum.map(list, &model/1)}
  defp model(x) when is_float(x), do: Quiddity.Value.normalize(x)
  defp model(x), do: x

  defp run(text, decoders) do
    try do
      case :json.decode(text, :ok, decoders) do
        {term, :ok, rest} ->
          if Regex.match?(~r/\A[ \t\n\r]*\z/, rest),
            do: {:ok, term},
            else: {:error, "unexpected text after the JSON value"}
      end
    rescue
      e in ErlangError -> {:error, "not JSON: #{inspect(e.original)}"}
      e in ArgumentError -> {:error, Exception.message(e)}
    catch
      {:duplicate, name} -> {:error, "the member name #{inspect(name)} is repeated"}
    end
  end

  defp integer(text) do
    n = String.to_integer(text)
    if n >= @min and n <= @max, do: n, else: Quiddity.Value.normalize(:erlang.float(n))
  end

  defp object_finish(pairs, old_acc) do
    map = Map.new(pairs)

    if map_size(map) != length(pairs) do
      {name, _} =
        pairs
        |> Enum.frequencies_by(&elem(&1, 0))
        |> Enum.find(fn {_, n} -> n > 1 end)

      throw({:duplicate, name})
    end

    {map, old_acc}
  end
end
