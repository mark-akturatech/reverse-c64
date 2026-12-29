// state: a callee runs with the stack pointer its JSR left (the caller's minus 2), a handler
// with the interrupted code's minus 3 (its vector is $FFFE: nothing else is pushed). The
// snapshot starts at `start` with SP = $F6; after the PHA the JSR leaves $F3 in `sub`, and the
// handler can be taken only in `loop` (SP $F6 again) or right after the CLI
* = $4000
start:  sei
        lda #$5a
        pha
        jsr sub
        pla
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$35
        sta $01
        cli
loop:   jmp loop
sub:    tsx
peek:   lda $0101,x
        sta $c000
        rts
irq:    tsx
hseen:  stx $c001
        lda $dc0d
        rti
