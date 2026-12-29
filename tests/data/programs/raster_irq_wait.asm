// A main loop that waits for its raster interrupt (play-sessions 1.1): the handler, through
// $FFFE with the KERNAL banked out, sets `flag` and acknowledges the VIC; the main loop counts
// the frames in `count`. Saved mid-loop as a snapshot with $D01A = 1 and the compare at line
// $28, the machine must take the interrupt: a snapshot that leaves the VIC's raster latch set
// (and the CPU's line low) stays in `wait` forever.
* = $c000
start:  lda flag
wait:   beq start
        lda #0
        sta flag
        inc count
        jmp start
irq:    pha
        lda #1
        sta flag
        sta $d019
        pla
        rti
flag:   .byte 0
count:  .byte 0
* = $fffe
        .word irq
