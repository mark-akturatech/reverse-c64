// a PRG whose load range covers the I/O area ($D000-$DFFF): its bytes there belong in the RAM
// under I/O (as an autostart injects the file), not in the chips; the code banks I/O out and
// copies $D000-$D0FF to $C000, then puts I/O back and stays in a loop
BasicUpstart2(start)
start:  sei
        lda #$34
        sta $01
        ldx #0
copy:   lda $d000,x
        sta $c000,x
        inx
        bne copy
        lda #$37
        sta $01
        cli
done:   jmp done

*=$d000 "under io"
        .fill 256, $ff - i   // $D020 holds $DF, not a border colour the boot leaves
*=$dd00 "cia 2"
        .byte $03, $00, $00   // $DD02 = $00: CIA 2's port A all inputs if it reached the chip
