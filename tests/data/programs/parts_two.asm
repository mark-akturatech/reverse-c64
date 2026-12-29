// parts_two: a second part at $0950 (longer than parts_one), entered as the interrupt handler;
// it calls the loader's `helper` and `exit_part` and leaves through the KERNAL's exit.
.label helper = $0900
.label exit_part = $0910
* = $0950
start:  inc $d019
        ldx #0
loop:   lda text,x
        sta $0400,x
        inx
        cpx #8
        bne loop
        lda #3
        jsr helper
        jsr exit_part
        jmp $ea81
text:   .text "PART TWO"
        .fill 40, $20
