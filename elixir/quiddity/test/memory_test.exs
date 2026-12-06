defmodule Quiddity.MemoryTest do
  # Digesting holds nothing of the value: a container keeps only its
  # children's contributions (spec 3.6), at most 33 bytes each. Copying the
  # input is not a conformance failure, but it is a performance bug, so this
  # digests a few megabytes in a process whose memory is limited to a small
  # fraction of them.
  use ExUnit.Case, async: true

  alias Quiddity.Identity

  # In words (8 bytes each): 2 MB, far above what digesting needs and far
  # below the size of the data, so that the process is killed only if the
  # value, or a large part of it, is copied.
  @bound 256_000

  # Runs `f` in a process limited to `@bound` words, counting the binaries it
  # references, which are held outside its heap (`include_shared_binaries`
  # needs OTP 27). Returns why it ended: `:killed` if it went over.
  defp limited(f) do
    limit = %{size: @bound, kill: true, error_logger: false, include_shared_binaries: true}
    {pid, ref} = :erlang.spawn_opt(f, [:monitor, max_heap_size: limit])

    receive do
      {:DOWN, ^ref, :process, ^pid, reason} -> reason
    end
  end

  test "digesting holds nothing of the value" do
    # Under a map, whose entries are sorted: the records must not be held to
    # sort them.
    records =
      for i <- 1..40 do
        %{
          "id" => i,
          "body" => String.duplicate("x", 100_000),
          "tags" => ["a", String.duplicate("b", 40)],
          "nested" => %{"k" => [String.duplicate("y", 1000), String.duplicate("z", 1000)]},
          "ignored" => String.duplicate("w", 10_000)
        }
      end

    # A process reads a persistent term without copying it, so the data is
    # not counted against the digesting process's limit.
    key = {__MODULE__, make_ref()}
    :persistent_term.put(key, %{"records" => records})
    on_exit(fn -> :persistent_term.erase(key) end)

    record =
      {:object,
       id: :integer,
       body: :string,
       tags: {:set, :string},
       nested: {:map, :string, {:list, :string}}}

    catalogue = Identity.new!({:object, records: {:list, record}})

    for {what, f} <- [
          {"Quiddity.digest!", fn -> Quiddity.digest!(:persistent_term.get(key)) end},
          {"an identity", fn -> Quiddity.digest!(:persistent_term.get(key), catalogue) end}
        ] do
      assert limited(f) == :normal, "#{what} went over #{@bound} words"
    end
  end
end
