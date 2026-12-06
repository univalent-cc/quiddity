defmodule Quiddity.VectorsTest do
  # The language-neutral test vectors (test-vectors/quiddity-v1.json), which
  # every implementation must reproduce.
  use ExUnit.Case, async: true

  alias Quiddity.{Digest, Encoder, Encoding, Identity}

  @path Path.expand("../../../test-vectors/quiddity-v1.json", __DIR__)

  if File.exists?(@path) do
    @vectors (case Quiddity.JSON.decode(File.read!(@path)) do
                {:ok, v} -> v
              end)

    defp vectors, do: @vectors

    # The vectors' typed notation, encoded by Quiddity.Encoder calls.
    defp encode(enc, %{"null" => nil}), do: Encoder.null(enc)
    defp encode(enc, %{"bool" => b}), do: Encoder.bool(enc, b)
    defp encode(enc, %{"int" => n}), do: Encoder.int(enc, String.to_integer(n))
    defp encode(enc, %{"string" => s}), do: Encoder.string(enc, s)
    defp encode(enc, %{"code_points" => cps}), do: Encoder.string(enc, Identity.Text.wtf8(cps))

    defp encode(enc, %{"bytes" => hex}),
      do: Encoder.string(enc, Base.decode16!(hex, case: :lower))

    defp encode(enc, %{"list" => items}),
      do:
        Encoder.list(enc, fn l ->
          Enum.reduce(items, l, fn x, l -> Encoder.item_with(l, &encode(&1, x)) end)
        end)

    defp encode(enc, %{"set" => items}),
      do:
        Encoder.set(enc, fn s ->
          Enum.reduce(items, s, fn x, s -> Encoder.member_with(s, &encode(&1, x)) end)
        end)

    defp encode(enc, %{"map" => entries}) do
      Encoder.map(enc, fn m ->
        Enum.reduce(entries, m, fn [k, v], m ->
          Encoder.entry_with(m, &encode(&1, k), &encode(&1, v))
        end)
      end)
    end

    defp encode(enc, %{"float" => hex}) do
      <<bits::64>> = Base.decode16!(hex, case: :lower)
      <<sign::1, exp::11, frac::52>> = <<bits::64>>

      cond do
        exp == 0x7FF and frac != 0 ->
          Encoder.float(enc, :nan)

        exp == 0x7FF and sign == 0 ->
          Encoder.float(enc, :infinity)

        exp == 0x7FF ->
          Encoder.float(enc, :neg_infinity)

        true ->
          <<x::float-64>> = <<bits::64>>
          Encoder.float(enc, x)
      end
    end

    # The encoding of a vector's value.
    defp encoding(value), do: Encoding.new() |> encode(value) |> Encoding.encoding()

    defp hex(bin), do: Base.encode16(bin, case: :lower)

    defp check_digests(digest, case_) do
      assert to_string(digest) == case_["digest"]
      assert to_string(Digest.mini(digest)) == case_["digest128"]
      assert to_string(Digest.micro(digest)) == case_["digest64"]
    end

    test "values" do
      for c <- vectors()["values"] do
        e = encoding(c["value"])
        assert hex(e) == c["encoding"], c["name"]
        check_digests(Encoding.digest(e), c)
      end
    end

    test "domains" do
      for c <- vectors()["domains"] do
        structural = Encoding.digest(encoding(c["value"]))
        assert to_string(structural) == c["structural"]
        check_digests(Digest.in_domain(structural, c["label"]), c)
      end
    end

    # JSON texts are read by Elixir's own JSON module, into the values a
    # program works with, which are then digested. Those values cannot hold
    # what some texts test:
    #
    #   * multiset: a map holds one entry per key, so an object with a
    #     repeated member name loses all but one;
    #   * beyond-64-bit-int: JSON.decode reads integers exactly, where spec
    #     2.7 rounds those outside 64 bits to binary64.
    @elixir_values_cannot ["multiset", "beyond-64-bit-int"]

    test "JSON texts" do
      for c <- vectors()["json"],
          not Enum.any?(Map.get(c, "tags", []), &(&1 in @elixir_values_cannot)) do
        check_digests(Quiddity.digest!(JSON.decode!(c["text"])), c)
      end
    end

    test "text forms" do
      for c <- vectors()["text_forms"] do
        case {c["valid"], Digest.parse(c["text"])} do
          {true, {:ok, d}} -> assert to_string(d) == String.downcase(c["text"])
          {false, :error} -> :ok
          other -> flunk("#{c["text"]} (#{c["requirement"]}): #{inspect(other)}")
        end
      end
    end

    test "identities" do
      for c <- vectors()["identities"] do
        name = c["name"]
        {:ok, id} = Identity.from_json(c["identity"])

        assert to_string(Quiddity.digest!(id)) == c["identity_digest"],
               "identity digest of #{name}"

        assert Identity.from_json(Identity.to_json(id)) == {:ok, id}, "#{name} round-trips"

        for case_ <- c["cases"] do
          source = case_["source"]

          case Quiddity.digest(source, id) do
            {:ok, digest} ->
              refute case_["error"], "#{name}: #{inspect(source)} must fail"

              encoding = Identity.Apply.apply!(id.root, id.definitions, source)

              assert hex(IO.iodata_to_binary(encoding)) == case_["encoding"],
                     "#{name}: #{inspect(source)}"

              check_digests(digest, case_)

            {:error, e} ->
              assert case_["error"], "#{name}: #{inspect(source)} failed: #{Exception.message(e)}"
          end
        end
      end
    end

    test "invalid identities" do
      for c <- vectors()["invalid_identities"] do
        assert {:error, %Quiddity.InvalidIdentity{}} = Identity.from_json(c["identity"]),
               c["name"]
      end
    end

    test "same identity" do
      for c <- vectors()["same_identity"], json <- c["identities"] do
        {:ok, id} = Identity.from_json(json)
        assert to_string(Quiddity.digest!(id)) == c["identity_digest"], c["name"]
      end
    end

    test "the identity of identities" do
      c = vectors()["identity_of_identities"]
      {:ok, meta} = Identity.from_json(c["identity"])
      assert to_string(Quiddity.digest!(meta)) == c["identity_digest"]
      assert to_string(Quiddity.digest!(Identity.to_json(meta), meta)) == c["identity_digest"]
    end
  else
    @tag skip: "test-vectors/quiddity-v1.json is not present"
    test "vectors", do: :ok
  end
end
