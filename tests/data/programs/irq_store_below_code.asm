// state: the IRQ handler fills the eight sprite pointers at $07F8 with a counted `STA $07F8,X`.
// Before the handler's states are known, the store could reach any of 256 cells, and the
// program's own code lies among them ($0801 on). Taking those bytes as interrupt-written makes
// every operand unknown, the handler's own `LDX #$00` and `CPX #$08` too, so the count is never
// found and the guess keeps itself true. The handler writes eight cells; `marker` stays $05
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$05
        sta marker
        cli
loop:   lda marker
        cmp #$05
        beq loop
never:  inc $d020
        jmp loop
irq:    ldx #$00
fill:   lda frames,x
        sta $07f8,x
        inx
        cpx #$08
        bne fill
        jmp $ea31
marker: .byte 0
frames: .byte $80,$81,$82,$83,$84,$85,$86,$87
