// Testbench: memories, commit monitor, assertions and functional coverage.
`timescale 1ns/1ps
module tb_top;
    reg clk = 0, rst = 1;
    wire [31:0] imem_addr, dmem_addr, dmem_wdata;
    wire [3:0]  dmem_we;
    wire        halted;
    reg [31:0] imem [0:1023];
    reg [31:0] dmem [0:1023];
    integer i, trace, cov, cycles = 0, violations = 0;

    cpu dut (.clk(clk), .rst(rst), .imem_addr(imem_addr), .imem_data(imem[imem_addr[11:2]]),
             .dmem_addr(dmem_addr), .dmem_wdata(dmem_wdata), .dmem_we(dmem_we),
             .dmem_rdata(dmem[dmem_addr[11:2]]), .halted(halted));

    always #5 clk = ~clk;

    always @(posedge clk) begin
        if (dmem_we[0]) dmem[dmem_addr[11:2]][7:0]   <= dmem_wdata[7:0];
        if (dmem_we[1]) dmem[dmem_addr[11:2]][15:8]  <= dmem_wdata[15:8];
        if (dmem_we[2]) dmem[dmem_addr[11:2]][23:16] <= dmem_wdata[23:16];
        if (dmem_we[3]) dmem[dmem_addr[11:2]][31:24] <= dmem_wdata[31:24];
    end

    // ---------- monitor: one line per architectural effect ----------
    wire running = !rst && !dut.stop;
    always @(posedge clk) if (!rst) begin
        if (running && dut.wb_we) $fdisplay(trace, "R %0d %h", dut.wb_rd, dut.mw_value);
        if (dmem_we != 0) $fdisplay(trace, "S %h %h %b", dmem_addr, dmem_wdata, dmem_we);
    end

    // ---------- assertions ----------
    task violation(input [255:0] what);
        begin violations = violations + 1; if (violations < 10) $display("ASSERT %0s at %0t", what, $time); end
    endtask
    reg was_redirect = 0, was_stall = 0;
    reg [31:0] held_pc;
    always @(posedge clk) begin
        if (!rst) begin
            if (dut.regs[0] !== 32'b0) violation("x0 changed");
            if (dut.stop && dmem_we !== 4'b0) violation("store after halt");
            if (^dmem_we === 1'bx) violation("unknown write enable");
            if (was_redirect && (dut.fd_ir !== 32'h13 || dut.dx_ir !== 32'h13)) violation("flush missing");
            if (was_stall && (dut.dx_ir !== 32'h13 || dut.pc !== held_pc)) violation("stall did not hold");
        end
        was_redirect <= running && dut.redirect;
        was_stall    <= running && dut.load_use && !dut.redirect;
        held_pc      <= dut.pc;
    end

    // ---------- functional coverage ----------
    integer fwd [0:3], stall [0:1], br [0:15], op [0:127];
    always @(posedge clk) if (running) begin
        op[dut.dx_ir[6:0]] = op[dut.dx_ir[6:0]] + 1;
        if (dut.ex_uses1 && dut.ex_rs1 != 0) begin
            if (dut.xm_we && dut.xm_rd == dut.ex_rs1) fwd[0] = fwd[0] + 1;
            else if (dut.wb_we && dut.wb_rd == dut.ex_rs1) fwd[1] = fwd[1] + 1;
        end
        if (dut.ex_uses2 && dut.ex_rs2 != 0) begin
            if (dut.xm_we && dut.xm_rd == dut.ex_rs2) fwd[2] = fwd[2] + 1;
            else if (dut.wb_we && dut.wb_rd == dut.ex_rs2) fwd[3] = fwd[3] + 1;
        end
        if (dut.load_use && !dut.redirect) begin
            if (dut.id_rs1 == dut.dx_ir[11:7]) stall[0] = stall[0] + 1;
            if (dut.id_rs2 == dut.dx_ir[11:7]) stall[1] = stall[1] + 1;
        end
        if (dut.ex_op == 7'h63) br[{dut.f3, dut.cond}] = br[{dut.f3, dut.cond}] + 1;
    end

    initial begin
        for (i = 0; i < 4; i = i + 1) fwd[i] = 0;
        for (i = 0; i < 2; i = i + 1) stall[i] = 0;
        for (i = 0; i < 16; i = i + 1) br[i] = 0;
        for (i = 0; i < 128; i = i + 1) op[i] = 0;
        for (i = 0; i < 1024; i = i + 1) begin imem[i] = 32'h00100073; dmem[i] = 0; end
        $readmemh("prog.hex", imem);
        trace = $fopen("trace.txt", "w");
        repeat (3) @(negedge clk);
        rst = 0;
        while (!halted && cycles < 100000) begin @(posedge clk); cycles = cycles + 1; end
        repeat (4) @(posedge clk);
        cov = $fopen("coverage.txt", "w");
        $fdisplay(cov, "forward.rs1.from_mem %0d", fwd[0]);
        $fdisplay(cov, "forward.rs1.from_wb %0d", fwd[1]);
        $fdisplay(cov, "forward.rs2.from_mem %0d", fwd[2]);
        $fdisplay(cov, "forward.rs2.from_wb %0d", fwd[3]);
        $fdisplay(cov, "stall.load_use.rs1 %0d", stall[0]);
        $fdisplay(cov, "stall.load_use.rs2 %0d", stall[1]);
        for (i = 0; i < 16; i = i + 1)
            if (i[3:1] != 2 && i[3:1] != 3) $fdisplay(cov, "branch.funct3_%0d.taken_%0d %0d", i[3:1], i[0], br[i]);
        $fdisplay(cov, "opcode.lui %0d", op[7'h37]);
        $fdisplay(cov, "opcode.auipc %0d", op[7'h17]);
        $fdisplay(cov, "opcode.jal %0d", op[7'h6f]);
        $fdisplay(cov, "opcode.jalr %0d", op[7'h67]);
        $fdisplay(cov, "opcode.load %0d", op[7'h03]);
        $fdisplay(cov, "opcode.store %0d", op[7'h23]);
        $fdisplay(cov, "opcode.opimm %0d", op[7'h13]);
        $fdisplay(cov, "opcode.op %0d", op[7'h33]);
        $fclose(cov); $fclose(trace);
        if (halted && violations == 0) $display("SIM OK %0d", cycles);
        else $display("SIM BAD halted=%b violations=%0d", halted, violations);
        $finish;
    end
endmodule
