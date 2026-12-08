defmodule QuiddityTest do
  use ExUnit.Case, async: true

  doctest Quiddity
  doctest Quiddity.Value
  doctest Quiddity.Digest
  doctest Quiddity.Identity

  alias Quiddity.{Digest, Identity}

  # A duration digests as its integer nanoseconds, and a duration kind reads
  # it as a duration.
  defp assert_duration(duration, ns) do
    assert Quiddity.digest!(duration) == Quiddity.digest!(ns)
    assert Quiddity.digest!(duration, Identity.new!(:duration)) == Quiddity.digest!(ns)
  end

  describe "Elixir values" do
    test "map keys in any order, atoms or strings" do
      assert Quiddity.digest!(%{a: 1, b: 2}) == Quiddity.digest!(%{"b" => 2, "a" => 1})
    end

    test "numbers by value" do
      assert Quiddity.digest!(5) == Quiddity.digest!(5.0)
      assert Quiddity.digest!(0) == Quiddity.digest!(-0.0)
      refute Quiddity.digest!(true) == Quiddity.digest!(1)
    end

    test "atoms are their names" do
      assert Quiddity.digest!(:ok) == Quiddity.digest!("ok")
      assert Quiddity.digest!(nil) != Quiddity.digest!("nil")
    end

    test "a DateTime is an instant, whatever its time zone" do
      utc = ~U[2024-01-01 00:00:00Z]
      shifted = DateTime.add(utc, 0, :second) |> Map.put(:microsecond, {0, 6})

      assert Quiddity.digest!(utc, Identity.new!(:instant)) ==
               Quiddity.digest!(1_704_067_200_000_000_000)

      assert Quiddity.digest!(utc) == Quiddity.digest!(shifted)
      assert Quiddity.digest!(utc) == Quiddity.digest!(1_704_067_200_000_000_000)
    end

    test "dates as ISO 8601 text" do
      assert Quiddity.digest!(~D[2026-10-15]) == Quiddity.digest!("2026-10-15")
    end

    test "a date outside years 0 to 9999 has a sign and six digits, as ECMAScript writes it (spec 2.8)" do
      assert Quiddity.digest!(~D[0000-02-29]) == Quiddity.digest!("0000-02-29")
      assert Quiddity.digest!(Date.new!(10_000, 1, 1)) == Quiddity.digest!("+010000-01-01")
      assert Quiddity.digest!(Date.new!(-1, 12, 31)) == Quiddity.digest!("-000001-12-31")

      assert Quiddity.digest!(Date.new!(-1, 12, 31), Identity.new!(:string)) ==
               Quiddity.digest!("-000001-12-31")
    end

    test "a naive date-time as UTC, and a time of day as the time since midnight" do
      assert Quiddity.digest!(~N[2024-01-01 00:00:00.5]) ==
               Quiddity.digest!(~U[2024-01-01 00:00:00.5Z])

      assert Quiddity.digest!(~T[09:30:00.5]) == Quiddity.digest!(34_200_500_000_000)

      assert Quiddity.digest!(~T[09:30:00.5], Identity.new!(:duration)) ==
               Quiddity.digest!(34_200_500_000_000)
    end

    test "durations as integer nanoseconds, each field at a fixed length" do
      assert_duration(Duration.new!(second: 90), 90_000_000_000)

      assert Quiddity.digest!(Duration.new!(minute: 1, second: 30)) ==
               Quiddity.digest!(90_000_000_000)

      assert_duration(Duration.new!(week: 1, day: -1), 6 * 86_400_000_000_000)

      assert_duration(Duration.new!(second: -1, microsecond: {-5, 6}), -1_000_005_000)

      # The precision is how the microseconds are displayed, not their value.
      assert_duration(Duration.new!(second: 1, microsecond: {5, 3}), 1_000_005_000)

      assert_duration(Duration.new!(month: 1), 2_629_746_000_000_000)
      assert_duration(Duration.new!(year: 1), 31_556_952_000_000_000)
    end

    test "sets are unordered, and are not lists" do
      assert Quiddity.digest!(MapSet.new([1, 2])) == Quiddity.digest!(MapSet.new([2, 1]))
      refute Quiddity.digest!(MapSet.new([1, 2])) == Quiddity.digest!([1, 2])
    end

    test "what JSON cannot write is an error" do
      assert {:error, %Quiddity.Error{message: "a tuple" <> _}} = Quiddity.digest({1, 2})
      assert {:error, %Quiddity.Error{path: "$[0]"}} = Quiddity.digest(a: 1)
      assert {:error, %Quiddity.Error{message: message}} = Quiddity.digest(URI.parse("x"))
      assert message =~ "does not implement Quiddity.Digester"
      assert_raise Quiddity.Error, fn -> Quiddity.digest!(%{a: [{1, 2}]}) end
    end

    test "keys that become equal keep both entries" do
      # The vector "map duplicate key" (spec 2.1).
      both = "sha256:2996e6e26a86d84e41f79d0af9810f427a15df52d5373f30a93e4d380a1eebf6"
      assert to_string(Quiddity.digest!(%{"k" => 2, :k => 1})) == both
      assert to_string(Quiddity.digest!(%{"k" => 1, :k => 2})) == both

      assert Quiddity.digest!(%{1 => "x", 1.0 => "y"}) ==
               Quiddity.digest!(%{1.0 => "x", 1 => "y"})
    end

    test "errors say where" do
      assert {:error, %Quiddity.Error{path: "$.a[1]"}} = Quiddity.digest(%{a: [1, {2}]})
    end
  end

  describe "digests" do
    test "agree with the Rust crate's README" do
      digest = Quiddity.digest!("Moby Dick")
      assert to_string(Digest.micro(digest)) == "sha256-64:0fee15a3fd24f466"
    end

    test "text forms round-trip, and encode to JSON as text" do
      d = Quiddity.digest!([1, 2])
      assert Digest.parse!(to_string(d)) == d
      assert JSON.encode!(%{etag: d}) == ~s({"etag":"#{d}"})
      assert Jason.encode!(%{etag: d}) == ~s({"etag":"#{d}"})
      assert inspect(d) == "#Quiddity.Digest<#{d}>"
    end

    test "domains" do
      d = Quiddity.digest!(%{to: "bob", amount: 100})
      refute Digest.in_domain(d, "example.payment") == Digest.in_domain(d, "example.refund")
      assert_raise ArgumentError, fn -> Digest.in_domain(d, "") end
      assert_raise ArgumentError, fn -> Digest.in_domain(Digest.micro(d), "x") end
    end
  end
end
