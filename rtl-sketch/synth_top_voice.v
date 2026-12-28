// synth_top_voice.v -- THE VOICE ALONE as a top (issue #1049): what a voice-only
// chip is, measured against one wafer.space quarter slot.
//
// GENERATED FILE -- do not edit. tools/gen_synth_top_voice.py derives this file
// from synth_top.v; `make verify` runs its --check and refuses a stale copy.
// Every line outside the drum section is synth_top.v's, byte for byte.
//
// What is here: the SPI link (spi_ctl), the voice (voice_dp: three oscillators,
// mixer, envelopes, the ladder, VCA, volume, the master mix) and i2s_tx, under
// the same frame schedule, resets and write port as the joined chip.
// What is not: drum_regs and drum_kit. The master mix is told the drum input is
// ready in every cycle and its two drum buses are zero, so it never waits for a
// section that is not there. A SEC = 1 write still crosses the link and is dropped.
//
// synth_top.v itself is untouched: it is a compiled source of the Arty image and
// its published verification binds to those bytes (docs/pnr-voice-only.md).
//
// Negative controls, as `ifdef defines:
//   INJECT_BUG_DRUM_READY_STALL  the drum input is never ready: the master mix
//                                waits forever, no sample is strobed
//   INJECT_BUG_VOICE_SILENT      a note is driven over SPI and the pins carry silence
// The DRUM_BUS_STALE and DRUM_DONE_NOWAIT controls below are synth_top.v's and
// are inert here (their bus is constant zero); they are kept so the shared text
// is the joined chip's and not a hand-edited copy of it.
`default_nettype none
module synth_top_voice #(
    parameter GO_CYCLE = 8,
    parameter ENVS  = 18,
    parameter PATHS = 23,
    parameter MODES = 16,
    parameter NUMS  = 11,
    parameter STOPS = 11,
    parameter WITH_UART = 0,          // second control front end on the UART pins
    parameter UART_BAUD = 115_200,
    parameter UART_EVQ_DEPTH = 64,
    parameter UART_WRQ_DEPTH = 8
)(
    input  wire clk,          // 12.288 MHz
    input  wire rst_n_pad,    // active-low reset from the MCU
    // control link (DR 0007)
    input  wire sck,
    input  wire mosi,
    input  wire cs_n,
    output wire miso,
    // control link (USB-UART bridge; unused when WITH_UART = 0)
    input  wire uart_rxd,
    output wire uart_txd,
    // audio (contract 13)
    output wire bclk,
    output wire lrclk,
    output wire sdata
);
    // ---- reset synchroniser ------------------------------------------------------
    reg [1:0] rst_q;
    always @(posedge clk) rst_q <= {rst_q[0], rst_n_pad};
    wire rst_n = rst_q[1];

    // ---- the frame: cycle counter, tick, go, frame counter, overrun flag ----------
    reg [7:0]  cyc;
    reg [15:0] frame;
    reg        overrun;
    wire tick = (cyc == 8'd0);
    wire go   = (cyc == GO_CYCLE[7:0]);
    wire voice_busy, drum_busy;
    always @(posedge clk) begin
        if (!rst_n) begin cyc <= 8'd0; frame <= 16'd0; overrun <= 1'b0; end
        else begin
            cyc <= cyc + 8'd1;
            if (tick) frame <= frame + 16'd1;
            if (tick && (voice_busy || drum_busy)) overrun <= 1'b1;     // a defect if it ever sets
        end
    end

    // ---- the link and the write port (DR 0007 revision 2) ----------------------------
    wire        spi_wr_valid, spi_wr_flag, spi_wr_sec;
    wire [7:0]  spi_wr_addr;
    wire [31:0] spi_wr_data;
    wire        u_wr_valid, u_wr_flag, u_wr_sec;
    wire [7:0]  u_wr_addr;
    wire [31:0] u_wr_data;
    wire        fresh, overflow;
    wire [2:0]  q_count;
    spi_ctl u_spi (.clk(clk), .rst_n(rst_n), .sck(sck), .mosi(mosi), .cs_n(cs_n), .miso(miso),
                   .tick(tick), .frame(frame), .overrun(overrun),
                   .wr_valid(spi_wr_valid), .wr_flag(spi_wr_flag), .wr_sec(spi_wr_sec),
                   .wr_addr(spi_wr_addr), .wr_data(spi_wr_data),
                   .fresh(fresh), .overflow(overflow), .q_count(q_count));

    generate if (WITH_UART) begin : g_uart
        // The bridge may present writes only in the window cycles after the
        // SPI drain's last possible write: the drain pops at most the queue's
        // four entries, so spi_wr_valid cannot assert past cycle 1 + 4 = 5.
        // Two slots per frame, due-scheduled events before live writes.
        localparam integer UART_WIN_LO = GO_CYCLE - 2;
        wire uart_grant = (cyc >= UART_WIN_LO) && (cyc < GO_CYCLE);
        uart_bridge #(.CLK_HZ(12_288_000), .BAUD(UART_BAUD),
                      .EVQ_DEPTH(UART_EVQ_DEPTH), .WRQ_DEPTH(UART_WRQ_DEPTH)) u_uart (
            .clk(clk), .rst_n(rst_n), .rx(uart_rxd), .tx(uart_txd),
            .frame(frame), .grant(uart_grant),
            .wr_valid(u_wr_valid), .wr_flag(u_wr_flag), .wr_sec(u_wr_sec),
            .wr_addr(u_wr_addr), .wr_data(u_wr_data),
            .evq_count(), .wrq_count(),
            .evq_overflow(), .wrq_overflow(), .late_seen(), .resync_seen());
    end else begin : g_no_uart
        assign uart_txd = 1'b1;
        assign u_wr_valid = 1'b0;
        assign u_wr_flag = 1'b0;  assign u_wr_sec = 1'b0;
        assign u_wr_addr = 8'h00; assign u_wr_data = 32'h0;
    end endgenerate
    // the two sources are exclusive by construction (window vs drain); the
    // data mux picks the live source, never the idle one's X
    wire        wr_valid = spi_wr_valid | u_wr_valid;
    wire        wr_flag  = u_wr_valid ? u_wr_flag  : spi_wr_flag;
    wire        wr_sec   = u_wr_valid ? u_wr_sec   : spi_wr_sec;
    wire [7:0]  wr_addr  = u_wr_valid ? u_wr_addr  : spi_wr_addr;
    wire [31:0] wr_data  = u_wr_valid ? u_wr_data  : spi_wr_data;

    wire wr_voice = wr_valid && !wr_sec;                 // SEC = 0: the voice and master page
    wire wr_drum  = wr_valid &&  wr_sec;                 // SEC = 1: the drum section's page
    // RESET (SEC 0, 0x23) resets every datapath register of contract 14 and nothing on the link
    wire soft_rst  = wr_voice && (wr_addr == 8'h23);
    wire rst_n_dp  = rst_n & ~soft_rst;

    // ---- no drum section: THE VOICE ALONE (issue #1049) ---------------------------
    // tools/gen_synth_top_voice.py puts this block where synth_top.v has drum_regs,
    // drum_kit and their done/busy handshake. Nothing is ever reset, busy or valid;
    // both drum buses are zero; and the drum input is ready in EVERY cycle, so the
    // master mix never waits for a section that is not there and finishes each frame
    // on the voice's own cue. A SEC = 1 write still crosses the link and is dropped:
    // `wr_drum` has no reader here.
    wire                  d_soft_rst = 1'b0;
    wire                  rst_n_drum = rst_n & ~d_soft_rst;
    wire signed [21:0]    dmix = 22'sd0;              // the mix bus (15.5)
    wire signed [18:0]    body = 19'sd0;              // the body bus (15.6), Q4.15
    wire                  mix_valid = 1'b0;
    wire                  body_valid = 1'b0;
    wire                  drum_done;                  // the master mix's cue; set in every cycle
    assign drum_busy = 1'b0;
`ifdef INJECT_BUG_DRUM_READY_STALL
    // Negative control: the voice alone with its drum input never reported ready.
    // The master mix waits for a drum section that is not there: the voice is busy
    // at every tick and no sample is strobed.
    assign drum_done = 1'b0;
`else
    assign drum_done = 1'b1;
`endif

    // ---- the two integration defects this join can have, as negative controls ---------
    // Both produce PLAUSIBLE audio -- a full kit under a note, one frame out of
    // step -- which is why they are here rather than left to inspection. A mix
    // that silently uses the previous frame's bus passes every check that looks
    // at the voice alone or the drums alone.
`ifdef INJECT_BUG_DRUM_BUS_STALE
    // The master mix takes the PREVIOUS frame's drum buses: the handshake is
    // satisfied, the format is right, the deadline is met, and the audio is one
    // frame stale.
    reg signed [21:0] dmix_q;
    reg signed [18:0] body_q;
    always @(posedge clk) if (!rst_n_drum) begin dmix_q <= 22'sd0; body_q <= 19'sd0; end
                          else if (go) begin dmix_q <= dmix; body_q <= body; end
    wire signed [21:0] dmix_v = dmix_q;
    wire signed [18:0] body_v = body_q;
    wire               done_v = 1'b1;
`elsif INJECT_BUG_DRUM_DONE_NOWAIT
    // The handshake removed and nothing else: the mix does not WAIT for this
    // frame's buses. Whether that is audible depends on whether the voice
    // reaches its drum stage before drum_kit finishes -- which is the question
    // the handshake exists to answer, and it must not be left to timing.
    wire signed [21:0] dmix_v = dmix;
    wire signed [18:0] body_v = body;
    wire               done_v = 1'b1;
`else
    wire signed [21:0] dmix_v = dmix;
    wire signed [18:0] body_v = body;
    wire               done_v = drum_done;
`endif

    // ---- the voice, the ladder, the master mix -------------------------------------------
    wire signed [15:0] sample_core;
    wire        sample_valid;
    voice_dp u_voice (.clk(clk), .rst_n(rst_n_dp), .go(go),
                      .wr_valid(wr_voice), .wr_flag(wr_flag), .wr_addr(wr_addr), .wr_data(wr_data),
                      .dmix(dmix_v), .body(body_v), .drum_done(done_v),
                      .sample(sample_core), .sample_valid(sample_valid), .busy(voice_busy),
                      .mixed(), .ae(), .fe(), .cut(), .k_eff(), .y19());

`ifdef INJECT_BUG_VOICE_SILENT
    // Negative control: a note is driven over SPI and the chip emits silence.
    wire signed [15:0] sample = 16'sd0;
`else
    wire signed [15:0] sample = sample_core;
`endif

    // ---- I2S -------------------------------------------------------------------------------
    i2s_tx u_i2s (.clk(clk), .rst_n(rst_n), .cyc(cyc), .sample_valid(sample_valid), .sample(sample),
                  .bclk(bclk), .lrclk(lrclk), .sdata(sdata));
endmodule
`default_nettype wire
