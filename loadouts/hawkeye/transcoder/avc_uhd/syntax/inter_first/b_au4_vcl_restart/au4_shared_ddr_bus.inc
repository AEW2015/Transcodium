// Single OS thread and one cooperative context for each live Verilated slice.
namespace {
constexpr unsigned lane_count = 4;
constexpr unsigned lane_credit = 4;
constexpr unsigned queue_depth = lane_count * lane_credit;
enum class Pause { clock, intent, done };

struct Offer {
    unsigned handle, plane, x, y, offset;
    bool operator==(const Offer& other) const {
        return handle == other.handle && plane == other.plane && x == other.x &&
               y == other.y && offset == other.offset;
    }
};

struct Intent {
    bool valid = false, has_credit = false, response_ready = false;
    Offer offer{};
};

struct Decision {
    bool grant = false, response = false;
    unsigned offset = 0;
};

struct Lane {
    ucontext_t context{};
    std::vector<char> stack = std::vector<char>(256 * 1024);
    Pause pause = Pause::clock;
    Intent intent{};
    Decision decision{};
    Offer stalled_offer{};
    bool held = false;
    uint64_t issued = 0, returned = 0, waited = 0, finish_cycle = 0;
    uint64_t address_hash = 14695981039346656037ull;
    unsigned outstanding = 0, peak = 0;
};

class Fabric;
Fabric* active_fabric = nullptr;

struct TaggedBeat {
    unsigned lane;
    uint64_t sequence, due;
    Offer offer;
};

class Fabric {
    ucontext_t scheduler{};
    std::array<Lane, lane_count> lanes;
    std::deque<TaggedBeat> fifo;
    std::function<void(unsigned)> execute;
    std::exception_ptr error;
    unsigned selected = 0, next_grant = 0;
    bool shared, ordered;
    uint64_t cycle = 0, command_beats = 0, return_beats = 0;
    uint64_t command_closed = 0, return_closed = 0, due_head_wait = 0;
    unsigned peak = 0;
    std::array<uint64_t, queue_depth + 1> occupancy{};

    static void lane_entry(int index) {
        Fabric& fabric = *active_fabric;
        try {
            fabric.execute(unsigned(index));
        } catch (...) {
            fabric.error = std::current_exception();
        }
        fabric.lanes[unsigned(index)].finish_cycle = fabric.cycle + 1;
        fabric.yield(Pause::done);
        std::terminate();
    }

    void resume(unsigned index) {
        selected = index;
        check(swapcontext(&scheduler, &lanes[index].context) == 0, "could not resume a slice context");
        if (error) std::rethrow_exception(error);
    }

    bool commit_memory() {
        bool live = false;
        int grant = -1;
        const bool command_open = !ordered || cycle % 7 >= 2;
        const bool return_open = !ordered || cycle % 17 != 0;
        for (unsigned shift = 0; shift < lane_count; ++shift) {
            const unsigned index = (next_grant + shift) % lane_count;
            Lane& lane = lanes[index];
            lane.decision = {};
            live |= lane.pause != Pause::done;
            const bool offering = lane.pause == Pause::intent && lane.intent.valid;
            check(!lane.held || (offering && lane.stalled_offer == lane.intent.offer),
                  "held DDR command changed before grant");
            const bool has_credit = lane.outstanding < lane_credit;
            check(!offering || lane.intent.has_credit == has_credit, "lane credit disagrees with ordered return FIFO");
            if (offering && has_credit && grant < 0) grant = int(index);
        }
        if (!live) return false;

        if (!fifo.empty() && cycle >= fifo.front().due) {
            const auto& head = fifo.front();
            Lane& lane = lanes[head.lane];
            if (!return_open) ++return_closed;
            else if (lane.pause != Pause::intent || !lane.intent.response_ready) ++due_head_wait;
            else {
                check(lane.outstanding > 0 && lane.returned == head.sequence,
                      "DDR response escaped its lane or reordered its sequence");
                lane.decision.response = true;
                lane.decision.offset = head.offer.offset;
                ++lane.returned;
                --lane.outstanding;
                ++return_beats;
                fifo.pop_front();
            }
        }

        if (grant >= 0 && !command_open) ++command_closed;
        if (grant >= 0 && command_open && fifo.size() < queue_depth) {
            const unsigned index = unsigned(grant);
            Lane& lane = lanes[index];
            const uint64_t latency = ordered ? 9 + cycle % 5 : 1;
            lane.decision.grant = true;
            fifo.push_back({index, lane.issued, cycle + latency, lane.intent.offer});
            ++lane.issued;
            ++lane.outstanding;
            lane.peak = std::max(lane.peak, lane.outstanding);
            ++command_beats;
            next_grant = (index + 1) % lane_count;
        }
        for (Lane& lane : lanes) {
            lane.held = lane.pause == Pause::intent && lane.intent.valid && !lane.decision.grant;
            if (lane.held) {
                lane.stalled_offer = lane.intent.offer;
                ++lane.waited;
            }
        }
        peak = std::max(peak, unsigned(fifo.size()));
        ++occupancy.at(fifo.size());
        return true;
    }

public:
    Fabric(bool use_shared, bool use_ordered, std::function<void(unsigned)> operation)
        : execute(std::move(operation)), shared(use_shared), ordered(use_ordered) {
        check(active_fabric == nullptr, "only one fabric simulator may run at once");
        active_fabric = this;
        for (unsigned index = 0; index < lane_count; ++index) {
            Lane& lane = lanes[index];
            check(getcontext(&lane.context) == 0, "cannot allocate slice context");
            lane.context.uc_stack.ss_sp = lane.stack.data();
            lane.context.uc_stack.ss_size = lane.stack.size();
            lane.context.uc_link = nullptr;
            makecontext(&lane.context, reinterpret_cast<void(*)()>(lane_entry), 1, int(index));
        }
    }

    void yield(Pause pause) {
        Lane& lane = lanes[selected];
        lane.pause = pause;
        check(swapcontext(&lane.context, &scheduler) == 0, "could not pause slice context");
    }

    bool uses_shared() const { return shared; }
    unsigned lane_index() const { return selected; }

    Decision memory_intent(Intent intent) {
        Lane& lane = lanes[selected];
        lane.intent = intent;
        yield(Pause::intent);
        return lane.decision;
    }

    void observe_read(const Offer& request) {
        Lane& lane = lanes[selected];
        for (unsigned value : {request.handle, request.plane, request.x, request.y, request.offset}) {
            lane.address_hash ^= value;
            lane.address_hash *= 1099511628211ull;
        }
    }

    void run() {
        for (unsigned index = 0; index < lane_count; ++index) resume(index);
        for (;;) {
            const auto live = std::any_of(lanes.begin(), lanes.end(), [](const Lane& lane) { return lane.pause != Pause::done; });
            if (!live) break;
            check(cycle < 20000000, "four-slice model stopped making progress");
            if (shared) check(commit_memory(), "shared fabric lost a live lane");
            for (unsigned index = 0; index < lane_count; ++index) {
                if (lanes[index].pause == Pause::intent) {
                    resume(index);
                    check(lanes[index].pause == Pause::clock, "reference handshake escaped the global clock edge");
                }
            }
            for (unsigned index = 0; index < lane_count; ++index) {
                if (lanes[index].pause == Pause::clock) resume(index);
            }
            ++cycle;
        }
        check(fifo.empty() && command_beats == return_beats, "picture barrier preceded DDR return drain");
        std::cout << "BARRIER " << cycle << ' ' << command_beats << ' ' << return_beats << ' ' << peak
                  << ' ' << command_closed << ' ' << return_closed << ' ' << due_head_wait << '\n';
        std::cout << "OCCUPANCY";
        for (auto count : occupancy) std::cout << ' ' << count;
        std::cout << '\n';
        for (unsigned index = 0; index < lane_count; ++index) {
            const Lane& lane = lanes[index];
            check(lane.outstanding == 0 && lane.issued == lane.returned, "slice retained an unreturned DDR credit");
            std::cout << "LANE_MEMORY " << index << ' ' << lane.finish_cycle << ' ' << lane.address_hash
                      << ' ' << lane.issued << ' ' << lane.returned << ' ' << lane.peak << ' ' << lane.waited << '\n';
        }
        active_fabric = nullptr;
    }
};

std::ostream& lane_trace() { return std::cout << "LANE " << active_fabric->lane_index() << ' '; }
} // namespace
