// parts_loader: a boot program that loads two parts by constant names to $0950 (SETLFS 1,8,1:
// each file's own address), each run as its interrupt handler ($0314 := $0950), and a data file
// to $C000 it never runs.
// Its helpers at $0900 are reached only through the parts: `helper` writes $D020 and keeps X
// and Y, `install` stores A, X and Y into the raster line and the IRQ vector and leaves through
// the KERNAL's interrupt exit, `exit_part` switches the raster interrupt off.
.macro load(name) {
        lda #1
        ldx #8
        ldy #1
        jsr $ffba               // SETLFS
        lda #5
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        lda #0
        jsr $ffd5               // LOAD
}
BasicUpstart2(start)
start:  load(name1)
        sei
        lda #<$0950
        sta $0314
        lda #>$0950
        sta $0315
        cli
        load(name2)
        load(name3)
idle:   jmp idle
        .encoding "petscii_upper"
name1:  .text "PART1"
name2:  .text "PART2"
name3:  .text "DATA1"

* = $0900 "helpers"
helper:     sta $d020           // $0900
            rts
install:    sta $d012           // $0904
            stx $0314
            sty $0315
            jmp $ea81
exit_part:  lda #0              // $0910
            sta $d01a
            rts
