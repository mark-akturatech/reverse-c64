// state: `start` masks interrupts and calls `setup`, which installs the handler and ends
// `CLI`, `RTS`. A call that kept the caller's I flag has `loop` run with interrupts masked, so
// the handler's `INC marker` never shows there and `marker` stays $05: the `BEQ` always takes
// and `seen` is dead. The callee cleared I: at `loop` the handler runs and the read is not known.
// `plain` sets no flag of the two, `part` sets I on one path only and `saved` puts it back with
// `PLP`: I is still set at `kept`
BasicUpstart2(start)
start:  sei
        lda #$05
        sta marker
        jsr plain
        jsr part
        jsr saved
kept:   jsr setup
loop:   lda marker
        cmp #$05
        beq loop
seen:   inc $d020
        jmp loop
setup:  lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
        rts
plain:  inc $d021
        rts
saved:  php
        cli
        inc $d022
        plp
        rts
part:   lda $d012
        bmi done
        sei
done:   rts
irq:    inc marker
        jmp $ea31
marker: .byte 0
