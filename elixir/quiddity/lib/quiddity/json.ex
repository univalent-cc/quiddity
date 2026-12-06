defmodule Quiddity.JSON do
  @moduledoc false
  # An identity's JSON form, read into Elixir terms. Integers are read
  # exactly, as Python and TypeScript read them, so that a value out of an
  # identity's range (a quantize step, a discriminant) is refused rather
  # than rounded into it. An object with a repeated member name is an error.
  # Elixir's JSON module keeps the first of repeated names, so OTP's :json
  # decoder is used.

  @doc "Decodes JSON text; `{:ok, term}` or `{:error, message}`."
  def decode(text) when is_binary(text) do
    run(text, %{null: nil, integer: &integer/1, object_finish: &object_finish/2})
  end

  defp run(text, decoders) do
    try do
      case :json.decode(text, :ok, decoders) do
        {term, :ok, rest} ->
          if Regex.match?(~r/\A[ \t\n\r]*\z/, rest),
            do: {:ok, term},
            else: {:error, "unexpected text after the JSON value"}
      end
    rescue
      e in ArgumentError -> {:error, Exception.message(e)}
      e in ErlangError -> {:error, "not JSON: #{inspect(e.original)}"}
    catch
      {:duplicate, name} -> {:error, "the member name #{inspect(name)} is repeated"}
    end
  end

  defp integer(text), do: String.to_integer(text)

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
