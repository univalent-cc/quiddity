defmodule Quiddity do
  @moduledoc """
  Stable digests of values, from the fields that make them what they are.

  A digest is the SHA-256 of a value's encoding (see `QUIDDITY_SPEC.md`),
  the same in every language and on every platform. Two values that mean
  the same thing have the same digest: map keys in any order, `1` and
  `1.0`, a `DateTime` in any time zone.

      iex> Quiddity.digest!(%{"a" => 1, "b" => [true, nil]}) ==
      ...>   Quiddity.digest!(%{b: [true, nil], a: 1.0})
      true

  ## Identities

  Which fields count, and how each is read, is an *identity*:

    * a struct's identity comes from its `Quiddity.Digester` implementation,
      usually derived (`@derive {Quiddity.Digester, except: [:last_opened]}`),
      and a struct can declare further named identities;
    * a `Quiddity.Identity` is an identity as data, built in code or read
      from its JSON form, which every implementation of quiddity reads,
      and applies to any value.

  ## Errors

  Functions that can fail return `{:ok, result}` or `{:error, exception}`,
  and their `!` variants raise the exception (`Quiddity.Error`).
  """

  alias Quiddity.{Digest, Encoding, Explain, Identity, Value}

  @doc """
  The digest of `value`, under an identity.

  `identity` is the name of one of a struct's identities (`:primary` by
  default), or a `Quiddity.Identity`, which applies to any value.

  ## Examples

      iex> {:ok, digest} = Quiddity.digest(%{"title" => "Moby Dick"})
      iex> to_string(digest)
      "sha256:2b9a626f5983b54b439c22562ed18f65a0331e34e4788d0471706330ed9cc541"

      iex> Quiddity.digest({:ok, 1})
      {:error, %Quiddity.Error{path: "$", message: "a tuple has no data-model value (a keyword list is a list of tuples); use a list or a map"}}
  """
  @spec digest(term, atom | Identity.t()) :: {:ok, Digest.t()} | {:error, Exception.t()}
  def digest(value, identity \\ :primary) do
    {:ok, digest!(value, identity)}
  rescue
    e in [Quiddity.Error] -> {:error, e}
  end

  @doc """
  The digest of `value`, as `digest/2`, raising `Quiddity.Error` if it has
  none.
  """
  @spec digest!(term, atom | Identity.t()) :: Digest.t()
  def digest!(value, identity \\ :primary)

  def digest!(value, %Identity{} = identity), do: Identity.Apply.digest!(identity, value)

  def digest!(%{__struct__: _} = struct, name) when is_atom(name),
    do: struct |> Encoding.iodata(name) |> Encoding.digest() |> in_domain(domain(struct, name))

  def digest!(value, :primary), do: value |> Encoding.iodata() |> Encoding.digest()
  def digest!(value, name) when is_atom(name), do: no_identity!(value, name)

  @doc """
  Why `value` has the digest it has, under an identity as `digest/2` takes
  it: the digest, its domain if it has one, and the value that was hashed,
  as text.

  The value shown is read back from the bytes the digest hashes, so it is
  exactly what counted: fields left out are absent, renamed keys have their
  new names, numbers are normalized and quantized values rounded, and the
  entries of maps and members of sets are in their canonical order. A value
  inside a list, set or map whose encoding is longer than 32 bytes is
  hashed as its digest (spec 3.6), which is shown after it, with its
  contents beneath. Two values have the same digest when their
  explanations are the same. The text is the same in every language that
  has `explain`.

  ## Examples

      iex> {:ok, text} =
      ...>   Quiddity.explain(%{"title" => "Dune", "pages" => 412.0, "tags" => MapSet.new(["war", "sf"])})
      iex> String.split(text, "\\n")
      [
        "digest: sha256:8f86c5140700dbe9bf2849942fd5840d64e0fcc45b7040994e908c564be9b32e",
        "map, 3 entries",
        ~s(  "pages": integer 412),
        ~s(  "tags": set, 2 members),
        ~s(    string "sf"),
        ~s(    string "war"),
        ~s(  "title": string "Dune")
      ]
  """
  @spec explain(term, atom | Identity.t()) :: {:ok, String.t()} | {:error, Exception.t()}
  def explain(value, identity \\ :primary) do
    {:ok, explain!(value, identity)}
  rescue
    e in [Quiddity.Error] -> {:error, e}
  end

  @doc """
  Why `value` has its digest, as `explain/2`, raising `Quiddity.Error` if it
  has none.
  """
  @spec explain!(term, atom | Identity.t()) :: String.t()
  def explain!(value, identity \\ :primary) do
    {{encoding, domain}, children} = Value.recording(fn -> encoded(value, identity) end)
    digest = encoding |> Encoding.digest() |> in_domain(domain)
    domain_line = if domain, do: ["domain: #{domain}"], else: []
    Enum.join(["digest: #{digest}"] ++ domain_line ++ [Explain.show(encoding, children)], "\n")
  end

  # The encoding of `value` under an identity, whole, and the identity's
  # domain.
  defp encoded(value, %Identity{} = id) do
    encoding = Identity.Apply.apply!(id.root, id.definitions, value)
    {IO.iodata_to_binary(encoding), id.domain}
  end

  defp encoded(%{__struct__: _} = struct, name) when is_atom(name),
    do: {Encoding.encode(struct, name), domain(struct, name)}

  defp encoded(value, :primary), do: {Encoding.encode(value), nil}
  defp encoded(value, name) when is_atom(name), do: no_identity!(value, name)

  # The domain of a struct's identity `name`, if it has one.
  defp domain(%{__struct__: module} = struct, name) do
    if Quiddity.Digester.impl_for(struct) && function_exported?(module, :__quiddity__, 1),
      do: module.__quiddity__({:domain, name})
  end

  defp no_identity!(value, name) do
    raise %Quiddity.Error{
      path: "$",
      message: "#{inspect(value)} is not a struct, so it has no identity #{inspect(name)}"
    }
  end

  @doc """
  The identity of a struct that derives `Quiddity.Digester`, as data: the
  identity, in its JSON form, that another language can apply to the
  struct's JSON form.

  `name` is one of the struct's identities, `:primary` by default. A
  field's kind is the one its `kind:` option declares; otherwise the one
  the struct's `@type t` typespec gives it (`String.t()` is a string,
  `DateTime.t()` and `NaiveDateTime.t()` an instant, `Duration.t()` and
  `Time.t()` a duration, `t | nil` optional, another struct's `t()` its
  identity, nested); otherwise `:any`. Typespecs are read from the
  compiled module, and are missing where its debug information is stripped,
  as in a default `mix release`; the fields then export as `:any`. Fields
  digested in ways this export cannot express (`flatten`) are an error.

  ## Examples

      iex> defmodule Example.Reading do
      ...>   @derive {Quiddity.Digester, fields: [price: [kind: :number, decimals: 2]]}
      ...>   defstruct [:price]
      ...> end
      iex> {:ok, id} = Quiddity.identity(Example.Reading)
      iex> Quiddity.Identity.to_json(id)["definitions"]["Reading"]
      %{"object" => %{"fields" => %{"price" => %{"decimals" => 2, "kind" => "number"}}}}
  """
  @spec identity(module, atom) :: {:ok, Identity.t()} | {:error, Exception.t()}
  def identity(module, name \\ :primary) do
    {:ok, identity!(module, name)}
  rescue
    e in [Quiddity.InvalidIdentity, Quiddity.Error] -> {:error, e}
  end

  @doc "The identity of a derived struct, as `identity/2`, raising on error."
  @spec identity!(module, atom) :: Identity.t()
  def identity!(module, name \\ :primary) do
    if Code.ensure_loaded?(module) and function_exported?(module, :__quiddity__, 1),
      do: module.__quiddity__({:identity, name}),
      else:
        raise(%Quiddity.Error{
          path: "$",
          message: "#{inspect(module)} does not derive Quiddity.Digester"
        })
  end

  defp in_domain(digest, nil), do: digest
  defp in_domain(digest, label), do: Digest.in_domain(digest, label)
end
