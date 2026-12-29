// vic_layout, snapshot: as snap_bank_nmi, but the program waits in a delay loop before it sets
// the VIC bank. That loop is left again, so it says nothing about what the bank is once the
// program is running: the handler's layout in the starting bank stays a guess
* = $0318
        .word nmi
* = $4000
start:  ldx #0
wait:   dex
        bne wait
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00
main:   lda #$1c
        sta $d018
loop:   jmp loop
nmi:    pha
        lda #$1e
        sta $d018
        pla
        rti
* = $3800
glyphs: .fill $800, (i * 7) & $ff | 1
