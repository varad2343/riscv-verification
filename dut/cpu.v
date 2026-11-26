// RV32I, 5-stage in-order pipeline: IF -> ID -> EX -> MEM -> WB
//  * forwarding from EX/MEM and MEM/WB into EX
//  * one-cycle stall on load-use
//  * branches and jumps resolve in EX (two instructions flushed when taken)
//  * EBREAK stops the processor once it reaches WB
`timescale 1ns/1ps
module cpu (
    input  wire        clk,
    input  wire        rst,
    output wire [31:0] imem_addr,
    input  wire [31:0] imem_data,
    output wire [31:0] dmem_addr,
    output wire [31:0] dmem_wdata,
    output wire [3:0]  dmem_we,     // byte enables
    input  wire [31:0] dmem_rdata,
    output reg         halted
);
    localparam LUI = 7'h37, AUIPC = 7'h17, JAL = 7'h6f, JALR = 7'h67, BRANCH = 7'h63,
               LOAD = 7'h03, STORE = 7'h23, OPIMM = 7'h13, OP = 7'h33, SYSTEM = 7'h73;
    localparam NOP = 32'h00000013;

    reg [31:0] regs [0:31];

    // ---------------- pipeline registers ----------------
    reg [31:0] pc;
    reg [31:0] fd_pc, fd_ir;
    reg [31:0] dx_pc, dx_ir, dx_a, dx_b, dx_imm;
    reg [31:0] xm_ir, xm_result, xm_store;
    reg [31:0] mw_ir, mw_value;

    function writes_rd(input [31:0] ir);
        case (ir[6:0])
            LUI, AUIPC, JAL, JALR, LOAD, OPIMM, OP: writes_rd = (ir[11:7] != 0);
            default: writes_rd = 0;
        endcase
    endfunction

    function uses_rs1(input [31:0] ir);
        case (ir[6:0])
            JALR, BRANCH, LOAD, STORE, OPIMM, OP: uses_rs1 = 1;
            default: uses_rs1 = 0;
        endcase
    endfunction

    function uses_rs2(input [31:0] ir);
        case (ir[6:0])
            BRANCH, STORE, OP: uses_rs2 = 1;
            default: uses_rs2 = 0;
        endcase
    endfunction

    // ---------------- ID ----------------
    wire [4:0] id_rs1 = fd_ir[19:15], id_rs2 = fd_ir[24:20];
    wire       wb_we  = writes_rd(mw_ir);
    wire [4:0] wb_rd  = mw_ir[11:7];

    // register file with write-through, so ID sees the value WB is writing now
    wire [31:0] id_a = (id_rs1 == 0) ? 32'b0 : (wb_we && wb_rd == id_rs1) ? mw_value : regs[id_rs1];
    wire [31:0] id_b = (id_rs2 == 0) ? 32'b0 : (wb_we && wb_rd == id_rs2) ? mw_value : regs[id_rs2];

    reg [31:0] id_imm;
    always @* begin
        case (fd_ir[6:0])
            LUI, AUIPC: id_imm = {fd_ir[31:12], 12'b0};
            JAL:    id_imm = {{12{fd_ir[31]}}, fd_ir[19:12], fd_ir[20], fd_ir[30:21], 1'b0};
            BRANCH: id_imm = {{20{fd_ir[31]}}, fd_ir[7], fd_ir[30:25], fd_ir[11:8], 1'b0};
            STORE:  id_imm = {{21{fd_ir[31]}}, fd_ir[30:25], fd_ir[11:7]};
            default: id_imm = {{21{fd_ir[31]}}, fd_ir[30:20]};
        endcase
    end

    wire load_use = (dx_ir[6:0] == LOAD) && (dx_ir[11:7] != 0) &&
                    ((uses_rs1(fd_ir) && id_rs1 == dx_ir[11:7]) ||
                     (uses_rs2(fd_ir) && id_rs2 == dx_ir[11:7]));

    // ---------------- EX ----------------
    wire [4:0] ex_rs1 = dx_ir[19:15], ex_rs2 = dx_ir[24:20];
    wire       xm_we  = writes_rd(xm_ir) && xm_ir[6:0] != LOAD;   // load data is not ready in MEM input
    wire [4:0] xm_rd  = xm_ir[11:7];

    wire ex_uses1 = uses_rs1(dx_ir), ex_uses2 = uses_rs2(dx_ir);   // observed by the testbench

    // newest value wins: EX/MEM before MEM/WB
    wire [31:0] fwd_a = (xm_we && xm_rd == ex_rs1) ? xm_result :
                        (wb_we && wb_rd == ex_rs1) ? mw_value : dx_a;
    wire [31:0] fwd_b = (xm_we && xm_rd == ex_rs2) ? xm_result :
                        (wb_we && wb_rd == ex_rs2) ? mw_value : dx_b;

    wire [6:0]  ex_op = dx_ir[6:0];
    wire [2:0]  f3    = dx_ir[14:12];
    wire        alt   = dx_ir[30] && (ex_op == OP || f3 == 3'b101);   // SUB, SRA, SRAI
    wire [31:0] opb   = (ex_op == OP) ? fwd_b : dx_imm;
    wire [4:0]  shamt = opb[4:0];
    wire signed [31:0] sra = $signed(fwd_a) >>> shamt;

    reg [31:0] alu;
    always @* begin
        case (f3)
            3'b000: alu = alt ? fwd_a - opb : fwd_a + opb;
            3'b001: alu = fwd_a << shamt;
            3'b010: alu = {31'b0, $signed(fwd_a) < $signed(opb)};
            3'b011: alu = {31'b0, fwd_a < opb};
            3'b100: alu = fwd_a ^ opb;
            3'b101: alu = alt ? sra : fwd_a >> shamt;
            3'b110: alu = fwd_a | opb;
            default: alu = fwd_a & opb;
        endcase
    end

    reg cond;
    always @* begin
        case (f3)
            3'b000: cond = (fwd_a == fwd_b);
            3'b001: cond = (fwd_a != fwd_b);
            3'b100: cond = ($signed(fwd_a) <  $signed(fwd_b));
            3'b101: cond = ($signed(fwd_a) >= $signed(fwd_b));
            3'b110: cond = (fwd_a <  fwd_b);
            3'b111: cond = (fwd_a >= fwd_b);
            default: cond = 0;
        endcase
    end

    wire        redirect = (ex_op == JAL) || (ex_op == JALR) || (ex_op == BRANCH && cond);
    wire [31:0] target   = (ex_op == JALR) ? ((fwd_a + dx_imm) & ~32'd1) : (dx_pc + dx_imm);

    reg [31:0] ex_result;
    always @* begin
        case (ex_op)
            LUI:         ex_result = dx_imm;
            AUIPC:       ex_result = dx_pc + dx_imm;
            JAL, JALR:   ex_result = dx_pc + 4;
            LOAD, STORE: ex_result = fwd_a + dx_imm;
            default:     ex_result = alu;
        endcase
    end

    // ---------------- MEM ----------------
    // nothing younger than EBREAK may touch memory
    wire stop = (mw_ir[6:0] == SYSTEM) || halted;
    wire [1:0] off = xm_result[1:0];
    assign imem_addr  = pc;
    assign dmem_addr  = xm_result;
    assign dmem_wdata = xm_store << (8 * off);
    assign dmem_we    = (xm_ir[6:0] != STORE || stop) ? 4'b0000 :
                        (xm_ir[14:12] == 3'b000) ? 4'b0001 << off :
                        (xm_ir[14:12] == 3'b001) ? 4'b0011 << off : 4'b1111;

    wire [31:0] shifted = dmem_rdata >> (8 * off);
    reg  [31:0] load_value;
    always @* begin
        case (xm_ir[14:12])
            3'b000: load_value = {{24{shifted[7]}}, shifted[7:0]};
            3'b001: load_value = {{16{shifted[15]}}, shifted[15:0]};
            3'b100: load_value = {24'b0, shifted[7:0]};
            3'b101: load_value = {16'b0, shifted[15:0]};
            default: load_value = shifted;
        endcase
    end

    // ---------------- sequential ----------------
    integer i;
    always @(posedge clk) begin
        if (rst) begin
            pc <= 0; halted <= 0;
            fd_ir <= NOP; dx_ir <= NOP; xm_ir <= NOP; mw_ir <= NOP;
            fd_pc <= 0; dx_pc <= 0; dx_a <= 0; dx_b <= 0; dx_imm <= 0;
            xm_result <= 0; xm_store <= 0; mw_value <= 0;
            for (i = 0; i < 32; i = i + 1) regs[i] <= 0;
        end else if (stop) begin
            halted <= 1;
        end else begin
            // WB
            if (wb_we) regs[wb_rd] <= mw_value;
            // MEM -> WB
            mw_ir <= xm_ir;
            mw_value <= (xm_ir[6:0] == LOAD) ? load_value : xm_result;
            // EX -> MEM
            xm_ir <= dx_ir; xm_result <= ex_result; xm_store <= fwd_b;
            // ID -> EX
            if (redirect || load_use) begin
                dx_ir <= NOP; dx_a <= 0; dx_b <= 0; dx_imm <= 0;
            end else begin
                dx_ir <= fd_ir; dx_pc <= fd_pc; dx_a <= id_a; dx_b <= id_b; dx_imm <= id_imm;
            end
            // IF -> ID
            if (redirect) begin
                pc <= target; fd_ir <= NOP;
            end else if (!load_use) begin
                pc <= pc + 4; fd_pc <= pc; fd_ir <= imem_data;
            end
        end
    end
endmodule
